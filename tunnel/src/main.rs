//! passerby-tunnel: a VPN Gate connection for one browser, not the whole computer.
//!
//! Connects to an OpenVPN server and offers a SOCKS5 proxy on 127.0.0.1. Traffic
//! passes through a TCP/IP stack inside this process, so no administrator rights
//! or system network changes are needed. If the VPN drops, the process exits and
//! the proxy with it: nothing can fall back to the direct connection.
//!
//! Usage: passerby-tunnel HOST PORT < config.ovpn
//!   HOST  the server's name, checked against its certificate
//!   PORT  local proxy port, or 0 to choose one
//! The configuration ends with a line "END". Prints "ready PORT", then runs until
//! the server drops, an error occurs, or standard input closes.
mod crypto;
mod openvpn;

use openvpn::Client;
use rustls::client::ResolvesClientCert;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, ServerName};
use rustls::sign::CertifiedKey;
use smoltcp::iface::{Config, Interface, SocketHandle, SocketSet};
use smoltcp::phy::{Device, DeviceCapabilities, Medium, RxToken, TxToken};
use smoltcp::socket::{dns, tcp};
use smoltcp::time::Instant as NetInstant;
use smoltcp::wire::{DnsQueryType, HardwareAddress, IpAddress, IpCidr, Ipv4Address};
use std::collections::VecDeque;
use std::net::{Ipv4Addr, SocketAddr};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{TcpListener, TcpStream, UdpSocket};
use tokio::sync::{mpsc, oneshot};

type Result<T> = std::result::Result<T, String>;
const HANDSHAKE_LIMIT: Duration = Duration::from_secs(12);
const SILENCE_LIMIT: Duration = Duration::from_secs(25);
const MTU: usize = 1400;

fn text<E: std::fmt::Display>(error: E) -> String {
    error.to_string()
}

// --- Configuration ----------------------------------------------------------

struct Settings {
    remote: SocketAddr,
    tcp: bool,
    tls: Arc<rustls::ClientConfig>,
}

fn section<'a>(config: &'a str, tag: &str) -> Result<&'a str> {
    let after = config.split_once(&format!("<{tag}>")).ok_or(format!("the configuration has no <{tag}>"))?.1;
    Ok(after.split_once(&format!("</{tag}>")).ok_or(format!("<{tag}> is not closed"))?.0)
}

fn read_settings(config: &str) -> Result<Settings> {
    let option = |name: &str| {
        config.lines().map(str::trim).find_map(|l| l.strip_prefix(name)?.strip_prefix(' ').map(str::to_owned))
    };
    if option("cipher").as_deref() != Some("AES-128-CBC") || option("auth").as_deref() != Some("SHA1") {
        return Err("only AES-128-CBC with SHA1 is supported".into());
    }
    let remote = option("remote").ok_or("the configuration names no server")?.replace(' ', ":");
    let certificates = |tag| -> Result<Vec<CertificateDer<'static>>> {
        rustls_pemfile::certs(&mut section(config, tag)?.as_bytes()).collect::<std::result::Result<_, _>>().map_err(text)
    };
    let key: PrivateKeyDer = rustls_pemfile::private_key(&mut section(config, "key")?.as_bytes())
        .map_err(text)?.ok_or("the configuration has no private key")?;
    let mut roots = rustls::RootCertStore::empty();
    for certificate in certificates("ca")? {
        roots.add(certificate).map_err(text)?;
    }
    // The server must prove its name with a certificate from the listed authority.
    // The client key is public: VPN Gate gives everyone the same one.
    #[allow(deprecated)] // the ring provider is small and builds everywhere
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let key = provider.key_provider.load_private_key(key).map_err(text)?;
    let shared = SharedCertificate(Arc::new(CertifiedKey::new(certificates("cert")?, key)));
    let tls = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions().map_err(text)?
        .with_root_certificates(roots)
        .with_client_cert_resolver(Arc::new(shared));
    Ok(Settings { remote: remote.parse().map_err(text)?, tcp: option("proto").as_deref() == Some("tcp"), tls: Arc::new(tls) })
}

/// VPN Gate's client certificate is an old X.509 v1 one. rustls refuses to load
/// those itself, but only the server needs to read it. Server certificates are
/// still fully verified.
#[derive(Debug)]
struct SharedCertificate(Arc<CertifiedKey>);

impl ResolvesClientCert for SharedCertificate {
    fn resolve(&self, _: &[&[u8]], _: &[rustls::SignatureScheme]) -> Option<Arc<CertifiedKey>> {
        Some(self.0.clone())
    }
    fn has_certs(&self) -> bool {
        true
    }
}

// --- Connection to the VPN server -------------------------------------------

/// Starts tasks that carry whole OpenVPN packets. A closed channel means it ended.
async fn transport(settings: &Settings) -> Result<(mpsc::Sender<Vec<u8>>, mpsc::Receiver<Vec<u8>>)> {
    let (out_tx, mut out_rx) = mpsc::channel::<Vec<u8>>(1024);
    let (in_tx, in_rx) = mpsc::channel(1024);
    if settings.tcp {
        let stream = tokio::time::timeout(Duration::from_secs(6), TcpStream::connect(settings.remote)).await
            .map_err(|_| "the server did not answer")?.map_err(text)?;
        stream.set_nodelay(true).map_err(text)?;
        let (reader, mut writer) = stream.into_split();
        tokio::spawn(async move {
            let mut reader = BufReader::with_capacity(1 << 16, reader);
            while let Ok(length) = reader.read_u16().await {
                let mut packet = vec![0; length as usize];
                if reader.read_exact(&mut packet).await.is_err() || in_tx.send(packet).await.is_err() {
                    break;
                }
            }
        });
        tokio::spawn(async move {
            let mut batch = vec![];
            while let Some(first) = out_rx.recv().await {
                batch.clear();
                let mut next = Some(first);
                while let Some(packet) = next {
                    batch.extend((packet.len() as u16).to_be_bytes());
                    batch.extend(packet);
                    next = if batch.len() < 1 << 16 { out_rx.try_recv().ok() } else { None };
                }
                if writer.write_all(&batch).await.is_err() {
                    break;
                }
            }
        });
    } else {
        let socket = Arc::new(UdpSocket::bind("0.0.0.0:0").await.map_err(text)?);
        socket.connect(settings.remote).await.map_err(text)?;
        let sender = socket.clone();
        tokio::spawn(async move {
            let mut buffer = [0; 4096];
            loop {
                match socket.recv(&mut buffer).await {
                    Ok(n) if in_tx.send(buffer[..n].to_vec()).await.is_ok() => {}
                    _ => break,
                }
            }
        });
        tokio::spawn(async move {
            while let Some(packet) = out_rx.recv().await {
                let _ = sender.send(&packet).await; // lost packets are resent anyway
            }
        });
    }
    Ok((out_tx, in_rx))
}

// --- The TCP/IP stack's view of the tunnel -----------------------------------

#[derive(Default)]
struct Wire {
    incoming: VecDeque<Vec<u8>>,
    outgoing: Vec<Vec<u8>>,
}
struct Rx(Vec<u8>);
struct Tx<'a>(&'a mut Vec<Vec<u8>>);

impl RxToken for Rx {
    fn consume<R, F: FnOnce(&[u8]) -> R>(self, f: F) -> R {
        f(&self.0)
    }
}
impl TxToken for Tx<'_> {
    fn consume<R, F: FnOnce(&mut [u8]) -> R>(self, len: usize, f: F) -> R {
        let mut packet = vec![0; len];
        let result = f(&mut packet);
        self.0.push(packet);
        result
    }
}
impl Device for Wire {
    type RxToken<'a> = Rx;
    type TxToken<'a> = Tx<'a>;
    fn receive(&mut self, _: NetInstant) -> Option<(Rx, Tx<'_>)> {
        Some((Rx(self.incoming.pop_front()?), Tx(&mut self.outgoing)))
    }
    fn transmit(&mut self, _: NetInstant) -> Option<Tx<'_>> {
        (self.outgoing.len() < 256).then_some(Tx(&mut self.outgoing))
    }
    fn capabilities(&self) -> DeviceCapabilities {
        let mut capabilities = DeviceCapabilities::default();
        capabilities.medium = Medium::Ip;
        capabilities.max_transmission_unit = MTU;
        capabilities
    }
}

// --- SOCKS5 for the browser --------------------------------------------------

enum Target {
    Address(Ipv4Addr),
    Name(String),
}

/// One browser connection, handed to the main loop once its target is known.
struct Request {
    target: Target,
    port: u16,
    ready: oneshot::Sender<bool>,
    to_browser: mpsc::Sender<Vec<u8>>,
    from_browser: mpsc::Receiver<Vec<u8>>,
}

async fn socks(mut stream: TcpStream, requests: mpsc::Sender<Request>, wake: Arc<tokio::sync::Notify>) -> std::io::Result<()> {
    stream.set_nodelay(true)?;
    let mut head = [0; 2];
    stream.read_exact(&mut head).await?;
    if head[0] != 5 {
        return Ok(());
    }
    stream.read_exact(&mut vec![0; head[1] as usize]).await?;
    stream.write_all(&[5, 0]).await?;
    let mut request = [0; 4];
    stream.read_exact(&mut request).await?;
    let target = match request[3] {
        1 => Target::Address(Ipv4Addr::from(stream.read_u32().await?)),
        3 => {
            let mut name = vec![0; stream.read_u8().await? as usize];
            stream.read_exact(&mut name).await?;
            let name = String::from_utf8_lossy(&name).into_owned();
            name.parse().map_or(Target::Name(name), Target::Address)
        }
        _ => return stream.write_all(&[5, 8, 0, 1, 0, 0, 0, 0, 0, 0]).await, // no IPv6
    };
    let port = stream.read_u16().await?;
    if request[1] != 1 {
        return stream.write_all(&[5, 7, 0, 1, 0, 0, 0, 0, 0, 0]).await; // only CONNECT
    }
    let (ready, is_ready) = oneshot::channel();
    let (to_browser, mut from_tunnel) = mpsc::channel::<Vec<u8>>(16);
    let (to_tunnel, from_browser) = mpsc::channel::<Vec<u8>>(16);
    let _ = requests.send(Request { target, port, ready, to_browser, from_browser }).await;
    if !is_ready.await.unwrap_or(false) {
        return stream.write_all(&[5, 4, 0, 1, 0, 0, 0, 0, 0, 0]).await;
    }
    stream.write_all(&[5, 0, 0, 1, 0, 0, 0, 0, 0, 0]).await?;
    let (mut reader, mut writer) = stream.into_split();
    let waker = wake.clone();
    tokio::spawn(async move {
        let mut buffer = vec![0; 32 * 1024];
        while let Ok(n) = reader.read(&mut buffer).await {
            if n == 0 || to_tunnel.send(buffer[..n].to_vec()).await.is_err() {
                break;
            }
            waker.notify_one();
        }
        drop(to_tunnel);
        waker.notify_one();
    });
    while let Some(data) = from_tunnel.recv().await {
        wake.notify_one(); // there is room for more
        writer.write_all(&data).await?;
    }
    writer.shutdown().await
}

struct Connection {
    handle: SocketHandle,
    request: Request2,
    pending: Vec<u8>,
    finished: bool,
    opened: Instant,
}
struct Request2 {
    ready: Option<oneshot::Sender<bool>>,
    to_browser: Option<mpsc::Sender<Vec<u8>>>,
    from_browser: mpsc::Receiver<Vec<u8>>,
}

/// Browser connections and name lookups running over the VPN.
struct Network {
    wire: Wire,
    interface: Interface,
    sockets: SocketSet<'static>,
    dns: SocketHandle,
    lookups: Vec<(dns::QueryHandle, Request)>,
    connections: Vec<Connection>,
    next_port: u16,
    epoch: Instant,
}

impl Network {
    fn new(assigned: &openvpn::Assigned) -> Self {
        let mut wire = Wire::default();
        let mut config = Config::new(HardwareAddress::Ip);
        config.random_seed = rand::random();
        let mut interface = Interface::new(config, &mut wire, NetInstant::ZERO);
        interface.update_ip_addrs(|a| a.push(IpCidr::new(IpAddress::Ipv4(assigned.address), 32)).unwrap());
        interface.routes_mut().add_default_ipv4_route(assigned.gateway).unwrap();
        // Lookups travel inside the VPN, to the server's resolver or a public one.
        let mut servers: Vec<IpAddress> = assigned.dns.iter().take(1).map(|&d| IpAddress::Ipv4(d)).collect();
        if servers.is_empty() {
            servers.push(IpAddress::Ipv4(Ipv4Address::new(1, 1, 1, 1)));
        }
        let mut sockets = SocketSet::new(vec![]);
        let dns = sockets.add(dns::Socket::new(&servers, (0..32).map(|_| None).collect::<Vec<_>>()));
        Network { wire, interface, sockets, dns, lookups: vec![], connections: vec![],
                  next_port: rand::random::<u16>() | 0xc000, epoch: Instant::now() }
    }

    fn now(&self) -> NetInstant {
        NetInstant::from_micros(self.epoch.elapsed().as_micros() as i64)
    }

    fn start(&mut self, request: Request) {
        match &request.target {
            Target::Address(address) => {
                let address = *address;
                self.connect(address, request)
            }
            Target::Name(name) => {
                let socket = self.sockets.get_mut::<dns::Socket>(self.dns);
                match socket.start_query(self.interface.context(), name, DnsQueryType::A) {
                    Ok(query) => self.lookups.push((query, request)),
                    Err(_) => drop(request.ready.send(false)),
                }
            }
        }
    }

    fn connect(&mut self, address: Ipv4Addr, request: Request) {
        // Large windows: servers are often a quarter of a second away.
        let buffer = |size| tcp::SocketBuffer::new(vec![0; size]);
        let mut socket = tcp::Socket::new(buffer(1 << 20), buffer(1 << 18));
        socket.set_nagle_enabled(false);
        socket.set_timeout(Some(smoltcp::time::Duration::from_secs(60)));
        socket.set_keep_alive(Some(smoltcp::time::Duration::from_secs(25)));
        self.next_port = if self.next_port == u16::MAX { 0xc000 } else { self.next_port + 1 };
        if socket.connect(self.interface.context(), (address, request.port), self.next_port).is_err() {
            let _ = request.ready.send(false);
            return;
        }
        self.connections.push(Connection {
            handle: self.sockets.add(socket), pending: vec![], finished: false, opened: Instant::now(),
            request: Request2 { ready: Some(request.ready), to_browser: Some(request.to_browser), from_browser: request.from_browser },
        });
    }

    /// Move data between browser and tunnel as far as it will go.
    fn run(&mut self) {
        let now = self.now();
        self.interface.poll(now, &mut self.wire, &mut self.sockets);
        for (query, request) in std::mem::take(&mut self.lookups) {
            let result = self.sockets.get_mut::<dns::Socket>(self.dns).get_query_result(query);
            match result {
                Err(dns::GetQueryResultError::Pending) => self.lookups.push((query, request)),
                Ok(addresses) => match addresses.iter().map(|IpAddress::Ipv4(a)| *a).next() {
                    Some(address) => self.connect(address, request),
                    None => drop(request.ready.send(false)),
                },
                Err(_) => drop(request.ready.send(false)),
            }
        }
        let sockets = &mut self.sockets;
        self.connections.retain_mut(|c| {
            let keep = c.step(sockets.get_mut::<tcp::Socket>(c.handle));
            if !keep {
                sockets.remove(c.handle);
            }
            keep
        });
        let now = self.now();
        self.interface.poll(now, &mut self.wire, &mut self.sockets);
    }

    fn delay(&mut self) -> Duration {
        let now = self.now();
        let delay = self.interface.poll_delay(now, &self.sockets).map_or(Duration::from_millis(250), Into::into);
        delay.clamp(Duration::from_millis(1), Duration::from_millis(250))
    }
}

impl Connection {
    /// Returns false once the connection is over.
    fn step(&mut self, socket: &mut tcp::Socket) -> bool {
        if self.request.ready.is_some() {
            if socket.may_send() {
                let _ = self.request.ready.take().unwrap().send(true);
            } else if !socket.is_open() || self.opened.elapsed() > Duration::from_secs(20) {
                let _ = self.request.ready.take().unwrap().send(false);
                socket.abort();
                return false;
            } else {
                return true;
            }
        }
        while let Some(to_browser) = &self.request.to_browser {
            if to_browser.is_closed() {
                socket.abort(); // the browser went away
                return true;
            }
            if !socket.can_recv() {
                if !socket.may_recv() {
                    self.request.to_browser = None; // the site is done sending
                }
                break;
            }
            let Ok(slot) = to_browser.try_reserve() else { break };
            if let Ok(data) = socket.recv(|b| { let n = b.len().min(32 * 1024); (n, b[..n].to_vec()) }) {
                slot.send(data);
            }
        }
        loop {
            if self.pending.is_empty() {
                match self.request.from_browser.try_recv() {
                    Ok(data) => self.pending = data,
                    Err(mpsc::error::TryRecvError::Empty) => break,
                    Err(mpsc::error::TryRecvError::Disconnected) => {
                        if !self.finished {
                            self.finished = true;
                            socket.close();
                        }
                        break;
                    }
                }
            }
            match socket.send_slice(&self.pending) {
                Ok(0) => break,
                Ok(sent) => drop(self.pending.drain(..sent)),
                Err(_) => {
                    self.pending.clear();
                    break;
                }
            }
        }
        // A socket in TimeWait has nothing left to deliver to the browser.
        socket.is_open() && !(self.request.to_browser.is_none() && socket.state() == tcp::State::TimeWait)
    }
}

// --- Main loop ----------------------------------------------------------------

async fn run() -> Result<()> {
    let arguments: Vec<String> = std::env::args().collect();
    let [_, host, port] = &arguments[..] else { return Err("usage: passerby-tunnel HOST PORT < config.ovpn".into()) };
    let mut input = BufReader::new(tokio::io::stdin());
    let mut config = String::new();
    loop {
        let start = config.len();
        if input.read_line(&mut config).await.map_err(text)? == 0 {
            return Err("the configuration did not end with END".into());
        }
        if config[start..].trim() == "END" {
            break;
        }
    }
    let settings = read_settings(&config)?;
    let name = ServerName::try_from(host.clone()).map_err(text)?;
    let listener = TcpListener::bind(("127.0.0.1", port.parse::<u16>().map_err(text)?)).await.map_err(text)?;

    let (to_server, mut from_server) = transport(&settings).await?;
    let mut client = Client::new(settings.tls.clone(), name, settings.tcp)?;
    let (request_tx, mut request_rx) = mpsc::channel(256);
    let wake = Arc::new(tokio::sync::Notify::new());
    let mut network: Option<Network> = None;
    let (started, mut key) = (Instant::now(), None);
    let mut rest = [0u8; 256];

    loop {
        if let Some(network) = &mut network {
            network.run();
            for packet in network.wire.outgoing.drain(..) {
                client.send(&packet);
            }
        }
        client.tick()?;
        for packet in client.outgoing() {
            to_server.send(packet).await.map_err(|_| "the server closed the connection")?;
        }
        if client.key_id() != key {
            key = client.key_id();
            eprintln!("key {} in use", key.unwrap_or(0));
        }
        if network.is_none() {
            if let Some(assigned) = &client.assigned {
                network = Some(Network::new(assigned));
                println!("ready {}", listener.local_addr().map_err(text)?.port());
            } else if started.elapsed() > HANDSHAKE_LIMIT {
                return Err("the server did not finish connecting".into());
            }
        } else if client.last_heard.elapsed() > SILENCE_LIMIT {
            return Err("the server stopped answering".into());
        }

        let delay = network.as_mut().map_or(Duration::from_millis(100), Network::delay);
        tokio::select! {
            packet = from_server.recv() => {
                let mut next = Some(packet.ok_or("the server closed the connection")?);
                let mut budget = 256; // take what has arrived, then let data flow on
                while let Some(packet) = next {
                    if let (Some(data), Some(network)) = (client.receive(&packet)?, network.as_mut()) {
                        network.wire.incoming.push_back(data);
                    }
                    budget -= 1;
                    next = if budget > 0 { from_server.try_recv().ok() } else { None };
                }
            }
            Some(request) = request_rx.recv() => if let Some(network) = &mut network { network.start(request) },
            accepted = listener.accept(), if network.is_some() => {
                if let Ok((stream, _)) = accepted {
                    let (requests, wake) = (request_tx.clone(), wake.clone());
                    tokio::spawn(async move { let _ = socks(stream, requests, wake).await; });
                }
            }
            n = input.read(&mut rest) => if n.unwrap_or(0) == 0 { return Ok(()) }, // the launcher is gone
            _ = wake.notified() => {}
            _ = tokio::time::sleep(delay) => {}
        }
    }
}

fn main() {
    let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
    let result = runtime.block_on(run());
    if let Err(message) = &result {
        eprintln!("error: {message}");
    }
    std::process::exit(result.is_err() as i32); // do not wait for a blocked stdin read
}
