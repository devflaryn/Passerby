//! OpenVPN's key derivation and data-packet encryption (AES-128-CBC, HMAC-SHA1).
//! These are the only algorithms VPN Gate's servers offer.
use aes::cipher::{block_padding::Pkcs7, BlockDecryptMut, BlockEncryptMut, KeyIvInit};
use hmac::{Hmac, Mac};
use rand::RngCore;

type Encryptor = cbc::Encryptor<aes::Aes128>;
type Decryptor = cbc::Decryptor<aes::Aes128>;

fn p_hash<M: Mac + hmac::digest::KeyInit>(secret: &[u8], seed: &[u8], len: usize) -> Vec<u8> {
    let mac = |parts: &[&[u8]]| {
        let mut m = <M as Mac>::new_from_slice(secret).expect("HMAC takes any key length");
        parts.iter().for_each(|p| m.update(p));
        m.finalize().into_bytes().to_vec()
    };
    let (mut a, mut out) = (mac(&[seed]), Vec::new());
    while out.len() < len {
        out.extend(mac(&[&a, seed]));
        a = mac(&[&a]);
    }
    out.truncate(len);
    out
}

/// The TLS 1.0 pseudo-random function, which OpenVPN uses for its own keys.
pub fn prf(secret: &[u8], label: &str, seeds: &[&[u8]], len: usize) -> Vec<u8> {
    let seed = [label.as_bytes(), &seeds.concat()].concat();
    let half = secret.len().div_ceil(2);
    let md5 = p_hash::<Hmac<md5::Md5>>(&secret[..half], &seed, len);
    let sha = p_hash::<Hmac<sha1::Sha1>>(&secret[secret.len() - half..], &seed, len);
    md5.iter().zip(sha).map(|(a, b)| a ^ b).collect()
}

pub struct DataKeys {
    send_cipher: [u8; 16],
    send_mac: [u8; 20],
    recv_cipher: [u8; 16],
    recv_mac: [u8; 20],
    next_id: u32,
    highest: u32,
    window: u64,
}

impl DataKeys {
    /// `block` is 256 bytes: cipher and HMAC keys, client to server then back.
    pub fn new(block: &[u8]) -> Self {
        DataKeys {
            send_cipher: block[0..16].try_into().unwrap(),
            send_mac: block[64..84].try_into().unwrap(),
            recv_cipher: block[128..144].try_into().unwrap(),
            recv_mac: block[192..212].try_into().unwrap(),
            next_id: 1,
            highest: 0,
            window: 0,
        }
    }

    /// Returns HMAC | IV | ciphertext(packet id | payload).
    pub fn seal(&mut self, payload: &[u8]) -> Vec<u8> {
        let mut iv = [0u8; 16];
        rand::thread_rng().fill_bytes(&mut iv);
        let plain = [&self.next_id.to_be_bytes()[..], payload].concat();
        self.next_id += 1;
        let body = Encryptor::new(&self.send_cipher.into(), &iv.into())
            .encrypt_padded_vec_mut::<Pkcs7>(&plain);
        let mut mac = <Hmac<sha1::Sha1> as Mac>::new_from_slice(&self.send_mac).unwrap();
        mac.update(&iv);
        mac.update(&body);
        [&mac.finalize().into_bytes()[..], &iv, &body].concat()
    }

    /// Checks and decrypts a packet. None means forged, damaged or replayed.
    pub fn open(&mut self, data: &[u8]) -> Option<Vec<u8>> {
        if data.len() < 52 {
            return None;
        }
        let (tag, rest) = data.split_at(20);
        let mut mac = <Hmac<sha1::Sha1> as Mac>::new_from_slice(&self.recv_mac).unwrap();
        mac.update(rest);
        mac.verify_slice(tag).ok()?;
        let iv: [u8; 16] = rest[..16].try_into().unwrap();
        let mut plain = Decryptor::new(&self.recv_cipher.into(), &iv.into())
            .decrypt_padded_vec_mut::<Pkcs7>(&rest[16..])
            .ok()?;
        let id = u32::from_be_bytes(plain.get(..4)?.try_into().unwrap());
        self.fresh(id).then(|| plain.split_off(4))
    }

    /// Sliding-window replay check over the last 64 packet ids.
    fn fresh(&mut self, id: u32) -> bool {
        if id == 0 {
            return false;
        }
        if id > self.highest {
            let shift = id - self.highest;
            self.window = if shift >= 64 { 0 } else { self.window << shift };
            self.window |= 1;
            self.highest = id;
            return true;
        }
        let age = self.highest - id;
        if age >= 64 || self.window & (1 << age) != 0 {
            return false;
        }
        self.window |= 1 << age;
        true
    }

    /// True when a new key should be negotiated before ids or safety run out.
    pub fn worn(&self) -> bool {
        self.next_id > 1 << 31
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pair() -> (DataKeys, DataKeys) {
        let block: Vec<u8> = (0..=255).collect();
        let swapped = [&block[128..], &block[..128]].concat();
        (DataKeys::new(&block), DataKeys::new(&swapped))
    }

    #[test]
    fn round_trip_then_replay_and_tampering_are_refused() {
        let (mut a, mut b) = pair();
        let (first, second) = (a.seal(b"hello"), a.seal(b"world"));
        assert_eq!(b.open(&second).unwrap(), b"world");
        assert_eq!(b.open(&first).unwrap(), b"hello"); // late but new
        assert!(b.open(&first).is_none());
        let mut bad = a.seal(b"x");
        *bad.last_mut().unwrap() ^= 1;
        assert!(b.open(&bad).is_none());
    }

    #[test]
    fn prf_depends_on_every_input_and_length() {
        let one = prf(b"secret", "label", &[b"a", b"b"], 100);
        assert_eq!(one.len(), 100);
        assert_eq!(one[..48], prf(b"secret", "label", &[b"ab"], 48)[..]);
        assert_ne!(one, prf(b"secreT", "label", &[b"a", b"b"], 100));
    }
}
