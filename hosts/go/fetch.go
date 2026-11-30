package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"syscall"
	"time"
)

// The fetch rules of 00 §11, for every URL someone else supplied.

var cgnat = netip.MustParsePrefix("100.64.0.0/10")

// addrRefused says whether rule 2 refuses a connection to this address.
func addrRefused(a netip.Addr, dev bool) bool {
	a = a.Unmap()
	switch {
	case a.IsLoopback():
		return !dev
	case a.IsPrivate(), a.IsLinkLocalUnicast(), a.IsLinkLocalMulticast(), a.IsInterfaceLocalMulticast(),
		a.IsMulticast(), a.IsUnspecified(), cgnat.Contains(a):
		return true
	case a.Is4() && a.As4()[0] == 0: // 0.0.0.0/8, "this network"
		return true
	}
	return false
}

// checkURL is rule 1 (with 00 §10.7): https, or http to localhost or 127.0.0.1 in development
// mode; at most 2,048 characters; no fragment, no user name or password. With literal set it
// also refuses a host that is an address rule 2 would refuse, and the name localhost outside
// development mode, so that such a URL answers 422 and is never fetched.
func checkURL(raw string, dev, literal bool) error {
	if len(raw) > 2048 || len([]rune(raw)) > 2048 {
		return errors.New("longer than 2048 characters")
	}
	if strings.ContainsAny(raw, " \t\r\n") {
		return errors.New("not a URL")
	}
	u, err := url.Parse(raw)
	if err != nil || !u.IsAbs() || u.Host == "" {
		return errors.New("not an absolute URL")
	}
	if u.Fragment != "" || strings.Contains(raw, "#") {
		return errors.New("has a fragment")
	}
	if u.User != nil {
		return errors.New("has a user name or password")
	}
	host := strings.ToLower(u.Hostname())
	switch u.Scheme {
	case "https":
	case "http":
		if !dev || (host != "localhost" && host != "127.0.0.1") {
			return errors.New("not an https URL")
		}
	default:
		return errors.New("not an https URL")
	}
	if literal {
		if a, err := netip.ParseAddr(host); err == nil && addrRefused(a, dev) {
			return errors.New("an address that may not be fetched")
		}
		if !dev && (host == "localhost" || strings.HasSuffix(host, ".localhost")) {
			return errors.New("an address that may not be fetched")
		}
	}
	return nil
}

// Fetcher makes requests by rules 2 to 7.
type Fetcher struct {
	dev       bool
	transport *http.Transport
	agent     string
}

func newFetcher(dev bool) *Fetcher {
	f := &Fetcher{dev: dev, agent: "htidp-go/1 (level 2)"}
	dialer := &net.Dialer{
		Timeout: 5 * time.Second,
		Control: func(network, address string, _ syscall.RawConn) error {
			ap, err := netip.ParseAddrPort(address)
			if err != nil {
				return fmt.Errorf("refused: %s", address)
			}
			if addrRefused(ap.Addr(), dev) {
				return fmt.Errorf("refused: an address 00 §11 rule 2 forbids")
			}
			return nil
		},
	}
	f.transport = &http.Transport{
		Proxy:                 nil,
		DialContext:           dialer.DialContext,
		TLSHandshakeTimeout:   5 * time.Second,
		ResponseHeaderTimeout: 10 * time.Second,
		MaxIdleConns:          20,
		IdleConnTimeout:       30 * time.Second,
		DisableCompression:    true,
	}
	return f
}

// Answer is what a fetch got.
type Answer struct {
	Status    int
	Header    http.Header
	Body      []byte
	FinalURL  string
	Permanent bool // every redirect followed was 301 or 308
}

var errTooLarge = errors.New("the answer is larger than 64 KiB")

// Do sends one request. body may be nil. A failure to get an answer is an error; any status
// is an answer.
func (f *Fetcher) Do(ctx context.Context, method, target string, body any, etag string) (*Answer, error) {
	return f.Signed(ctx, nil, method, target, body, etag)
}

// Push posts a sealed push message (32 §2.1) to a push service. It follows no redirects. The
// answer is the status, or an error when there was none.
func (f *Fetcher) Push(ctx context.Context, target string, body []byte, headers map[string]string) (int, error) {
	if err := checkURL(target, f.dev, false); err != nil {
		return 0, err
	}
	client := &http.Client{Transport: f.transport, Timeout: 10 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, bytes.NewReader(body))
	if err != nil {
		return 0, err
	}
	req.Header.Set("User-Agent", f.agent)
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, err
	}
	io.Copy(io.Discard, io.LimitReader(resp.Body, maxBody))
	resp.Body.Close()
	return resp.StatusCode, nil
}

// Signer gives the headers that sign one request (20 §9.1).
type Signer func(method, uri string, body []byte) http.Header

// setSignature puts a signature on req, replacing any from an earlier hop.
func setSignature(req *http.Request, sign Signer, body []byte) {
	for _, k := range []string{"Signature", "Signature-Input", "Content-Digest"} {
		req.Header.Del(k)
	}
	for k, v := range sign(req.Method, req.URL.String(), body) {
		req.Header[k] = v
	}
}

// Signed is Do with each hop signed by sign, when sign is not nil.
func (f *Fetcher) Signed(ctx context.Context, sign Signer, method, target string, body any, etag string) (*Answer, error) {
	if err := checkURL(target, f.dev, false); err != nil {
		return nil, err
	}
	var payload []byte
	if body != nil {
		var err error
		payload, err = jsonBytes(body)
		if err != nil {
			return nil, err
		}
	}
	ans := &Answer{Permanent: true}
	hops := 0
	client := &http.Client{
		Transport: f.transport,
		Timeout:   10 * time.Second,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			hops++
			if hops > 3 {
				return errors.New("more than 3 redirects")
			}
			code := req.Response.StatusCode
			if method == http.MethodPost && code != 307 && code != 308 {
				return http.ErrUseLastResponse
			}
			if code != 301 && code != 308 {
				ans.Permanent = false
			}
			if err := checkURL(req.URL.String(), f.dev, false); err != nil {
				return err
			}
			req.Header.Del("Cookie")
			req.Header.Del("Authorization")
			if sign != nil {
				var sent []byte
				if req.Method == http.MethodPost {
					sent = payload // 307 and 308 send the body again
				}
				setSignature(req, sign, sent)
			}
			return nil
		},
	}
	var rd io.Reader
	if payload != nil {
		rd = bytes.NewReader(payload)
	}
	req, err := http.NewRequestWithContext(ctx, method, target, rd)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", f.agent)
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
		req.GetBody = func() (io.ReadCloser, error) { return io.NopCloser(bytes.NewReader(payload)), nil }
	}
	if etag != "" {
		req.Header.Set("If-None-Match", etag)
	}
	if sign != nil {
		setSignature(req, sign, payload)
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, maxBody+1))
	if err != nil {
		return nil, err
	}
	if len(data) > maxBody {
		return nil, errTooLarge
	}
	ans.Status = resp.StatusCode
	ans.Header = resp.Header
	ans.Body = data
	ans.FinalURL = resp.Request.URL.String()
	if hops == 0 {
		ans.FinalURL = target
	}
	return ans, nil
}
