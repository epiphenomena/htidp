package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
	"unicode/utf8"
)

func jsonBytes(v any) ([]byte, error) { return json.Marshal(v) }

// secret is 128 bits from crypto/rand as unpadded base64url: 22 characters (00 §10.1).
func secret() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(b)
}

// randomID is an id (00 §13): 8 characters of base64url. The ids table makes it unique.
func randomID() string {
	b := make([]byte, 6)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(b)
}

// digest is the peer digest of 10 §4.2.
func digest(u string) string {
	h := sha256.Sum256([]byte(u))
	return "sha256:" + base64.RawURLEncoding.EncodeToString(h[:])
}

func etagOf(b []byte) string {
	h := sha256.Sum256(b)
	return `"` + hex.EncodeToString(h[:12]) + `"`
}

func hashOf(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// clockAhead is how far the dev clock has been moved, in milliseconds: only by POST /dev/clock,
// with HTIDP_DEV=1 (decision 220).
var clockAhead atomic.Int64

func now() int64 { return time.Now().Add(time.Duration(clockAhead.Load()) * time.Millisecond).Unix() }

// rfc writes a time as 00 §13 says: UTC, whole seconds, Z.
func rfc(t int64) Time {
	if t == 0 {
		return ""
	}
	return Time(time.Unix(t, 0).UTC().Format("2006-01-02T15:04:05Z"))
}

func parseRFC(s string) (int64, bool) {
	t, err := time.Parse("2006-01-02T15:04:05Z", s)
	if err != nil {
		return 0, false
	}
	return t.Unix(), true
}

// cut keeps the first n code points of s.
func cut(s string, n int) string {
	if utf8.RuneCountInString(s) <= n {
		return s
	}
	return string([]rune(s)[:n])
}

// maxAge reads max-age from a Cache-Control header; 0 when there is none.
func maxAge(cc string) int64 {
	for _, part := range strings.Split(cc, ",") {
		k, v, ok := strings.Cut(strings.TrimSpace(part), "=")
		if ok && strings.EqualFold(k, "max-age") {
			if n, err := strconv.ParseInt(strings.Trim(v, `"`), 10, 64); err == nil && n > 0 {
				return n
			}
		}
	}
	return 0
}

// redact keeps the first 6 characters of a secret in a path, for the log (00 §10.4).
func redact(path string) string {
	for _, p := range []string{"/i/", "/c/"} {
		if strings.HasPrefix(path, p) {
			rest := path[len(p):]
			sec, tail, _ := strings.Cut(rest, "/")
			if len(sec) > 6 {
				sec = sec[:6] + "..."
			}
			if tail != "" {
				tail = "/" + tail
			}
			return p + sec + tail
		}
	}
	return path
}
