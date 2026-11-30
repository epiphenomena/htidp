package main

import (
	"context"
	"errors"
	"log"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func main() {
	log.SetOutput(os.Stderr)
	log.SetFlags(log.LstdFlags)
	port := os.Getenv("PORT")
	if port == "" {
		port = "8000"
	}
	base := strings.TrimRight(os.Getenv("HTIDP_BASE_URL"), "/")
	if base == "" {
		base = "http://127.0.0.1:" + port
	}
	u, err := url.Parse(base)
	if err != nil || u.Host == "" {
		log.Fatalf("HTIDP_BASE_URL is not a URL: %q", base)
	}
	dir := os.Getenv("HTIDP_DATA")
	if dir == "" {
		tmp, err := os.MkdirTemp("", "htidp-go-")
		if err != nil {
			log.Fatal(err)
		}
		defer os.RemoveAll(tmp)
		dir = tmp
	} else if err := os.MkdirAll(dir, 0o700); err != nil {
		log.Fatal(err)
	}
	st, err := openStore(dir)
	if err != nil {
		log.Fatal(err)
	}
	defer st.Close()
	for _, pair := range strings.Split(os.Getenv("HTIDP_ACCOUNTS"), ",") {
		name, token, ok := strings.Cut(strings.TrimSpace(pair), ":")
		if !ok || name == "" || token == "" {
			continue
		}
		st.ensureAccount(name, token, name)
	}
	dev := os.Getenv("HTIDP_DEV") == "1"
	clients := map[string]bool{}
	for _, o := range strings.Split(os.Getenv("HTIDP_CLIENT_ORIGIN"), ",") {
		if o = strings.TrimRight(strings.TrimSpace(o), "/"); o != "" {
			clients[o] = true
		}
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	app := &App{base: base, origin: u.Scheme + "://" + u.Host, dev: dev, clients: clients, st: st,
		f: newFetcher(dev), ctx: ctx, kick: make(chan struct{}, 1), inflight: map[int64]bool{},
		streams: map[string]map[chan []byte]bool{}, eventsWait: 25 * time.Second, vapidSub: os.Getenv("HTIDP_VAPID_SUB"),
		relay: relayFromEnv(os.Getenv)}
	if s, err := strconv.ParseFloat(os.Getenv("HTIDP_EVENTS_WAIT"), 64); err == nil && s > 0 {
		app.eventsWait = time.Duration(s * float64(time.Second))
	}
	if app.vapidSub == "" {
		app.vapidSub = "mailto:operator@htidp.invalid"
	}
	srv := &http.Server{Addr: ":" + port, Handler: app, ReadHeaderTimeout: 10 * time.Second}
	go app.runJobs()
	go func() {
		<-ctx.Done()
		sctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		srv.Shutdown(sctx)
	}()
	log.Printf("htidp go host on %s (dev %v)", base, dev)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Print(err)
	}
	// Let running jobs see the closed context, then take the lock so none is mid-write.
	app.mu.Lock()
	app.mu.Unlock()
}
