// Package run has what all programs need: a log, an orderly end, and careful limits for servers.
package run

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

// Main calls work until it ends or the container is stopped, and ends the program with 1 after an error.
func Main(work func(context.Context) error) {
	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stdout, nil)))
	stop, done := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	err := work(stop)
	done()
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
}

// Serve answers requests until the context ends, and then gives those that run some seconds.
func Serve(ctx context.Context, listener net.Listener, server *http.Server) error {
	server.ReadHeaderTimeout = 5 * time.Second
	server.IdleTimeout = 30 * time.Second
	server.MaxHeaderBytes = 16 << 10
	server.ErrorLog = slog.NewLogLogger(slog.Default().Handler(), slog.LevelWarn)
	failed := make(chan error, 1)
	go func() { failed <- server.Serve(listener) }()
	slog.Info("started", "address", listener.Addr().String())
	select {
	case err := <-failed:
		return err
	case <-ctx.Done():
	}
	patience, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := server.Shutdown(patience); errors.Is(err, context.DeadlineExceeded) {
		return server.Close()
	} else if err != nil {
		return err
	}
	return nil
}
