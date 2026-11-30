package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"net/url"
	"strconv"
)

// Web Push from the standard library (32 §2.1): RFC 8291 message encryption with aes128gcm
// (RFC 8188), and the VAPID header of RFC 8292.

func hmac256(key []byte, parts ...[]byte) []byte {
	m := hmac.New(sha256.New, key)
	for _, p := range parts {
		m.Write(p)
	}
	return m.Sum(nil)
}

// pushKeys are the intermediate values of RFC 8291 §3.4, named as appendix A names them.
type pushKeys struct{ PRKKey, IKM, PRK, CEK, Nonce []byte }

func derivePushKeys(ecdhSecret, auth, uaPub, asPub, salt []byte) pushKeys {
	var k pushKeys
	k.PRKKey = hmac256(auth, ecdhSecret)
	k.IKM = hmac256(k.PRKKey, []byte("WebPush: info\x00"), uaPub, asPub, []byte{1})
	k.PRK = hmac256(salt, k.IKM)
	k.CEK = hmac256(k.PRK, []byte("Content-Encoding: aes128gcm\x00\x01"))[:16]
	k.Nonce = hmac256(k.PRK, []byte("Content-Encoding: nonce\x00\x01"))[:12]
	return k
}

// pushEncrypt seals plaintext for one subscription (uaPub, auth) with the sender key as and salt:
// one record, the header carrying the sender's public key.
func pushEncrypt(plaintext, uaPub, auth []byte, as *ecdh.PrivateKey, salt []byte) ([]byte, error) {
	ua, err := ecdh.P256().NewPublicKey(uaPub)
	if err != nil {
		return nil, err
	}
	if len(auth) != 16 || len(salt) != 16 {
		return nil, errors.New("auth and salt are 16 bytes")
	}
	secret, err := as.ECDH(ua)
	if err != nil {
		return nil, err
	}
	asPub := as.PublicKey().Bytes()
	k := derivePushKeys(secret, auth, uaPub, asPub, salt)
	block, _ := aes.NewCipher(k.CEK)
	gcm, _ := cipher.NewGCM(block)
	ct := gcm.Seal(nil, k.Nonce, append(append([]byte{}, plaintext...), 2), nil)
	out := append([]byte{}, salt...)
	out = binary.BigEndian.AppendUint32(out, 4096)
	out = append(out, byte(len(asPub)))
	out = append(out, asPub...)
	return append(out, ct...), nil
}

// pushDecrypt opens a body that pushEncrypt made, as the user agent does (for tests).
func pushDecrypt(body []byte, ua *ecdh.PrivateKey, auth []byte) ([]byte, error) {
	if len(body) < 21 || int(body[20]) != 65 || len(body) < 21+65+17 {
		return nil, errors.New("short")
	}
	salt, asPub, ct := body[:16], body[21:86], body[86:]
	as, err := ecdh.P256().NewPublicKey(asPub)
	if err != nil {
		return nil, err
	}
	secret, err := ua.ECDH(as)
	if err != nil {
		return nil, err
	}
	k := derivePushKeys(secret, auth, ua.PublicKey().Bytes(), asPub, salt)
	block, _ := aes.NewCipher(k.CEK)
	gcm, _ := cipher.NewGCM(block)
	pt, err := gcm.Open(nil, k.Nonce, ct, nil)
	if err != nil || len(pt) == 0 || pt[len(pt)-1] != 2 {
		return nil, errors.New("does not open")
	}
	return pt[:len(pt)-1], nil
}

// pointOk is true for an uncompressed P-256 point on the curve (a subscription's p256dh).
func pointOk(p []byte) bool {
	_, err := ecdh.P256().NewPublicKey(p)
	return err == nil && len(p) == 65
}

// newPushPrivate is a fresh P-256 scalar: the host's VAPID key, or a sender key.
func newPushPrivate() *ecdh.PrivateKey {
	k, err := ecdh.P256().GenerateKey(rand.Reader)
	if err != nil {
		panic(err)
	}
	return k
}

const (
	pushTTL   = 86400
	signalTTL = 60
)

// pushHeaders are the headers of one push: the encoding, TTL, Urgency, and VAPID (RFC 8292).
// ttl is pushTTL, or signalTTL for a signal: a call is over before a day is (32 §2.1, 40 §8).
func pushHeaders(vapid *ecdh.PrivateKey, endpoint, urgency, sub string, now int64, ttl int) (map[string]string, error) {
	u, err := url.Parse(endpoint)
	if err != nil || u.Scheme == "" || u.Host == "" {
		return nil, errors.New("not a URL")
	}
	header, _ := json.Marshal(map[string]string{"typ": "JWT", "alg": "ES256"})
	claims, _ := json.Marshal(struct {
		Aud string `json:"aud"`
		Exp int64  `json:"exp"`
		Sub string `json:"sub"`
	}{u.Scheme + "://" + u.Host, now + 12*3600, sub})
	input := b64u(header) + "." + b64u(claims)
	priv, err := ecdsa.ParseRawPrivateKey(elliptic.P256(), vapid.Bytes())
	if err != nil {
		return nil, err
	}
	h := sha256.Sum256([]byte(input))
	r, s, err := ecdsa.Sign(rand.Reader, priv, h[:])
	if err != nil {
		return nil, err
	}
	sig := make([]byte, 64)
	r.FillBytes(sig[:32])
	s.FillBytes(sig[32:])
	level := "normal"
	if urgency == "interrupt" {
		level = "high"
	}
	return map[string]string{
		"Content-Encoding": "aes128gcm",
		"Content-Type":     "application/octet-stream",
		"TTL":              strconv.Itoa(ttl),
		"Urgency":          level,
		"Authorization":    "vapid t=" + input + "." + b64u(sig) + ", k=" + b64u(vapid.PublicKey().Bytes()),
	}, nil
}
