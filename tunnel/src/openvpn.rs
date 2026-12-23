//! The client side of the OpenVPN protocol, without any input or output of its
//! own: feed it packets, collect packets to send.
//!
//! A connection has "keys" 0-7. Key 0 starts with a hard reset. Later keys start
//! with a soft reset, from either side, and replace the old one. Each has its own
//! TLS session, carried in control packets that are numbered, acknowledged and
//! resent. Data packets are encrypted with keys derived from that TLS session.
use crate::crypto::{prf, DataKeys};
use rand::RngCore;
use rustls::{pki_types::ServerName, ClientConfig, ClientConnection};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::io::{Read, Write};
use std::sync::Arc;
use std::time::{Duration, Instant};

const SOFT_RESET: u8 = 3;
const CONTROL: u8 = 4;
const ACK: u8 = 5;
const DATA_V1: u8 = 6;
const HARD_RESET_CLIENT: u8 = 7;
const HARD_RESET_SERVER: u8 = 8;
const DATA_V2: u8 = 9;

const PING: [u8; 16] = [
    0x2a, 0x18, 0x7b, 0xf3, 0x64, 0x1e, 0xb4, 0xcb, 0x07, 0xed, 0x2d, 0x0a, 0x98, 0x1f, 0xc7, 0x48,
];
const RESEND: Duration = Duration::from_millis(1500);
const REKEY: Duration = Duration::from_secs(3300);
const CHUNK: usize = 1100;

struct Unacked {
    id: u32,
    op: u8,
    payload: Vec<u8>,
    sent: Option<Instant>,
}

struct Key {
    id: u8,
    tls: ClientConnection,
    next_id: u32,
    unacked: VecDeque<Unacked>,
    expected: u32,
    early: BTreeMap<u32, Vec<u8>>,
    acks: Vec<u32>,
    secret: [u8; 112], // pre-master (48), random 1 (32), random 2 (32)
    hello_sent: bool,
    plain: Vec<u8>,
    data: Option<DataKeys>,
    started: Instant,
}

/// What the server assigned to us.
#[derive(Debug, Clone)]
pub struct Assigned {
    pub address: std::net::Ipv4Addr,
    pub gateway: std::net::Ipv4Addr,
    pub dns: Vec<std::net::Ipv4Addr>,
}

pub struct Client {
    config: Arc<ClientConfig>,
    name: ServerName<'static>,
    tcp: bool,
    session: [u8; 8],
    remote: Option<[u8; 8]>,
    keys: HashMap<u8, Key>,
    current: Option<u8>,
    peer: Option<[u8; 3]>,
    out: Vec<Vec<u8>>,
    pub assigned: Option<Assigned>,
    asked: Option<Instant>,
    last_sent: Instant,
    pub last_heard: Instant,
    rekey_after: Duration,
}

impl Client {
    pub fn new(config: Arc<ClientConfig>, name: ServerName<'static>, tcp: bool) -> Result<Self, String> {
        let mut session = [0u8; 8];
        rand::thread_rng().fill_bytes(&mut session);
        let now = Instant::now();
        // For tests: renegotiate early instead of after 55 minutes.
        let rekey_after = std::env::var("PASSERBY_REKEY_SECONDS")
            .ok().and_then(|s| s.parse().ok()).map_or(REKEY, Duration::from_secs);
        let mut client = Client {
            config, name, tcp, session, remote: None, keys: HashMap::new(), current: None,
            peer: None, out: vec![], assigned: None, asked: None, last_sent: now, last_heard: now,
            rekey_after,
        };
        client.start_key(0, HARD_RESET_CLIENT)?;
        Ok(client)
    }

    fn start_key(&mut self, id: u8, op: u8) -> Result<(), String> {
        let tls = ClientConnection::new(self.config.clone(), self.name.clone()).map_err(|e| e.to_string())?;
        let mut secret = [0u8; 112];
        rand::thread_rng().fill_bytes(&mut secret);
        let first = Unacked { id: 0, op, payload: vec![], sent: None };
        self.keys.insert(id, Key {
            id, tls, next_id: 1, unacked: VecDeque::from([first]), expected: 0,
            early: BTreeMap::new(), acks: vec![], secret, hello_sent: false, plain: vec![],
            data: None, started: Instant::now(),
        });
        Ok(())
    }

    /// Handle one packet from the server. Returns an IP packet if it held one.
    pub fn receive(&mut self, packet: &[u8]) -> Result<Option<Vec<u8>>, String> {
        let Some((&first, rest)) = packet.split_first() else { return Ok(None) };
        let (op, id) = (first >> 3, first & 7);
        if op == DATA_V1 || op == DATA_V2 {
            let body = if op == DATA_V2 { rest.get(3..).unwrap_or(&[]) } else { rest };
            let plain = self.keys.get_mut(&id).and_then(|k| k.data.as_mut()).and_then(|d| d.open(body));
            if plain.is_some() {
                self.last_heard = Instant::now();
            }
            return Ok(plain.filter(|p| p[..] != PING));
        }
        self.receive_control(op, id, rest)?;
        Ok(None)
    }

    fn receive_control(&mut self, op: u8, id: u8, rest: &[u8]) -> Result<(), String> {
        if !matches!(op, SOFT_RESET | CONTROL | ACK | HARD_RESET_SERVER) || rest.len() < 9 {
            return Ok(());
        }
        let sender: [u8; 8] = rest[..8].try_into().unwrap();
        let count = rest[8] as usize;
        let mut at = 9 + count * 4;
        if rest.len() < at + if count > 0 { 8 } else { 0 } {
            return Ok(());
        }
        let acked: Vec<u32> = rest[9..at].chunks(4).map(|c| u32::from_be_bytes(c.try_into().unwrap())).collect();
        if count > 0 {
            if rest[at..at + 8] != self.session {
                return Ok(()); // not a reply to us
            }
            at += 8;
        }
        match self.remote {
            None if op == HARD_RESET_SERVER => self.remote = Some(sender),
            Some(known) if known == sender => {}
            _ => return Ok(()),
        }
        self.last_heard = Instant::now();
        // Ids are reused after 7, so a finished old key may still hold this one.
        let taken = self.keys.get(&id).is_some_and(|k| k.data.is_none() || self.current == Some(id));
        if op == SOFT_RESET && !taken {
            self.start_key(id, SOFT_RESET)?;
        }
        let Some(key) = self.keys.get_mut(&id) else { return Ok(()) };
        key.unacked.retain(|u| !acked.contains(&u.id));
        if op == ACK || rest.len() < at + 4 {
            return Ok(());
        }
        let number = u32::from_be_bytes(rest[at..at + 4].try_into().unwrap());
        key.acks.push(number);
        if number >= key.expected && number < key.expected + 64 {
            key.early.insert(number, rest[at + 4..].to_vec());
        }
        while let Some(payload) = key.early.remove(&key.expected) {
            key.expected += 1;
            let mut input = &payload[..];
            while !input.is_empty() {
                key.tls.read_tls(&mut input).map_err(|e| e.to_string())?;
                key.tls.process_new_packets().map_err(|e| format!("TLS: {e}"))?;
            }
        }
        let mut buffer = [0u8; 4096];
        while let Ok(n) = key.tls.reader().read(&mut buffer) {
            if n == 0 {
                break;
            }
            key.plain.extend(&buffer[..n]);
        }
        self.progress(id)
    }

    /// Advance the conversation inside a key's TLS session.
    fn progress(&mut self, id: u8) -> Result<(), String> {
        let (tcp, session, remote) = (self.tcp, self.session, self.remote);
        let key = self.keys.get_mut(&id).unwrap();
        if !key.hello_sent && !key.tls.is_handshaking() {
            key.hello_sent = true;
            let options = format!(
                "V4,dev-type tun,link-mtu {},tun-mtu 1500,proto {},cipher AES-128-CBC,auth SHA1,keysize 128,key-method 2,tls-client\0",
                if tcp { 1559 } else { 1557 }, if tcp { "TCPv4_CLIENT" } else { "UDPv4" });
            let info = "IV_VER=2.6.12\nIV_PROTO=2\nIV_CIPHERS=AES-128-CBC\n\0";
            let mut hello = vec![0, 0, 0, 0, 2];
            hello.extend(key.secret);
            // VPN Gate's published login. Some servers want it besides the certificate.
            for text in [options.as_str(), "vpn\0", "vpn\0", info] {
                hello.extend((text.len() as u16).to_be_bytes());
                hello.extend(text.as_bytes());
            }
            key.tls.writer().write_all(&hello).map_err(|e| e.to_string())?;
        }
        if key.hello_sent && key.data.is_none() && key.plain.len() >= 71 {
            let length = u16::from_be_bytes([key.plain[69], key.plain[70]]) as usize;
            if key.plain[..5] != [0, 0, 0, 0, 2] {
                return Err("the server sent an unexpected key message".into());
            }
            if key.plain.len() >= 71 + length {
                let (master, random) = key.secret.split_at(48);
                let theirs = &key.plain[5..69];
                let master = prf(master, "OpenVPN master secret", &[&random[..32], &theirs[..32]], 48);
                let block = prf(&master, "OpenVPN key expansion",
                    &[&random[32..], &theirs[32..], &session, &remote.unwrap()], 256);
                key.data = Some(DataKeys::new(&block));
                key.plain.clear(); // any user name fields that follow are unused
                self.current = Some(id);
                self.keys.retain(|&k, v| k == id || (v.data.is_some() && v.started.elapsed() < REKEY * 2));
                return Ok(());
            }
        }
        while let Some(end) = key.plain.iter().position(|&b| b == 0) {
            if key.data.is_none() {
                break;
            }
            let line: Vec<u8> = key.plain.drain(..=end).collect();
            let line = String::from_utf8_lossy(&line[..end]).into_owned();
            if let Some(options) = line.strip_prefix("PUSH_REPLY,") {
                self.assigned = Some(parse_push(options)?);
                self.peer = options.split(',').find_map(|o| o.strip_prefix("peer-id "))
                    .and_then(|p| p.trim().parse::<u32>().ok())
                    .map(|p| p.to_be_bytes()[1..].try_into().unwrap());
                break;
            } else if line.starts_with("AUTH_FAILED") {
                return Err("the server refused the login".into());
            }
        }
        Ok(())
    }

    /// Encrypt an IP packet for sending.
    pub fn send(&mut self, payload: &[u8]) {
        let Some(id) = self.current else { return };
        let Some(data) = self.keys.get_mut(&id).and_then(|k| k.data.as_mut()) else { return };
        let sealed = data.seal(payload);
        let mut packet = Vec::with_capacity(sealed.len() + 4);
        match self.peer {
            Some(peer) => {
                packet.push(DATA_V2 << 3 | id);
                packet.extend(peer);
            }
            None => packet.push(DATA_V1 << 3 | id),
        }
        packet.extend(sealed);
        self.out.push(packet);
        self.last_sent = Instant::now();
    }

    /// Timers: resends, keep-alives, address requests and key renewal.
    pub fn tick(&mut self) -> Result<(), String> {
        let now = Instant::now();
        if let Some(id) = self.current {
            if self.assigned.is_none() && self.asked.map_or(true, |t| now - t > Duration::from_secs(2)) {
                self.asked = Some(now);
                let key = self.keys.get_mut(&id).unwrap();
                key.tls.writer().write_all(b"PUSH_REQUEST\0").map_err(|e| e.to_string())?;
            }
            if now - self.last_sent > Duration::from_secs(3) {
                self.send(&PING);
            }
            let key = &self.keys[&id];
            let next = if id == 7 { 1 } else { id + 1 };
            let worn = key.started.elapsed() > self.rekey_after || key.data.as_ref().is_some_and(|d| d.worn());
            let pending = self.keys.get(&next).is_some_and(|k| k.data.is_none());
            if worn && !pending {
                self.start_key(next, SOFT_RESET)?;
            }
        }
        for key in self.keys.values_mut() {
            let mut stream = vec![];
            while key.tls.wants_write() {
                key.tls.write_tls(&mut stream).map_err(|e| e.to_string())?;
            }
            for chunk in stream.chunks(CHUNK) {
                key.unacked.push_back(Unacked { id: key.next_id, op: CONTROL, payload: chunk.to_vec(), sent: None });
                key.next_id += 1;
            }
            let header = |op: u8, acks: Vec<u32>| {
                let mut packet = vec![op << 3 | key.id];
                packet.extend(self.session);
                packet.push(acks.len() as u8);
                acks.iter().for_each(|a| packet.extend(a.to_be_bytes()));
                if !acks.is_empty() {
                    packet.extend(self.remote.unwrap());
                }
                packet
            };
            for item in key.unacked.iter_mut().take(4) {
                if item.sent.map_or(true, |t| !self.tcp && now - t > RESEND) {
                    item.sent = Some(now);
                    let take = key.acks.len().min(4);
                    let mut packet = header(item.op, key.acks.drain(..take).collect());
                    packet.extend(item.id.to_be_bytes());
                    packet.extend(&item.payload);
                    self.out.push(packet);
                }
            }
            while !key.acks.is_empty() {
                let take = key.acks.len().min(8);
                let packet = header(ACK, key.acks.drain(..take).collect());
                self.out.push(packet);
            }
        }
        Ok(())
    }

    pub fn outgoing(&mut self) -> Vec<Vec<u8>> {
        std::mem::take(&mut self.out)
    }

    pub fn key_id(&self) -> Option<u8> {
        self.current
    }
}

fn parse_push(options: &str) -> Result<Assigned, String> {
    let (mut local, mut second, mut gateway, mut dns) = (None, None, None, vec![]);
    for option in options.split(',') {
        let words: Vec<&str> = option.split_whitespace().collect();
        match words[..] {
            ["ifconfig", a, b] => (local, second) = (a.parse().ok(), b.parse::<std::net::Ipv4Addr>().ok()),
            ["route-gateway", g] => gateway = g.parse().ok(),
            ["dhcp-option", "DNS", d] => dns.extend(d.parse::<std::net::Ipv4Addr>().ok()),
            _ => {}
        }
    }
    let address = local.ok_or("the server assigned no address")?;
    let gateway = gateway.or(second).ok_or("the server gave no gateway")?;
    Ok(Assigned { address, gateway, dns })
}

#[cfg(test)]
mod tests {
    #[test]
    fn push_reply() {
        let got = super::parse_push(
            "ping 3,ping-restart 10,ifconfig 10.211.1.5 10.211.1.6,dhcp-option DNS 10.211.254.254,route-gateway 10.211.1.6,redirect-gateway def1").unwrap();
        assert_eq!(got.address.to_string(), "10.211.1.5");
        assert_eq!(got.gateway.to_string(), "10.211.1.6");
        assert_eq!(got.dns[0].to_string(), "10.211.254.254");
        assert!(super::parse_push("ping 3").is_err());
    }
}
