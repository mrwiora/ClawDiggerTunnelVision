// Command clawdigger-broker keeps the keys and answers the service on a Unix socket.
package main

import (
	"context"
	"errors"
	"flag"
	"io/fs"
	"net"
	"net/http"
	"os"
	"syscall"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/broker"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/control"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/github"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/run"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/secret"
)

func main() {
	file := flag.String("config", "/etc/clawdigger/clawdigger.yml", "settings file")
	socket := flag.String("socket", "/run/broker/broker.sock", "Unix socket for the service")
	flag.Parse()
	run.Main(func(ctx context.Context) error {
		handler, err := build(*file)
		if err != nil {
			return err
		}
		listener, err := listen(*socket)
		if err != nil {
			return err
		}
		return run.Serve(ctx, listener, &http.Server{Handler: handler})
	})
}

func build(file string) (http.Handler, error) {
	settings, err := config.Load(file)
	if err != nil {
		return nil, err
	}
	appKey, err := secret.Read(settings.AppKeyFile)
	if err != nil {
		return nil, err
	}
	app, err := github.New(settings.URL, settings.AppID, appKey)
	if err != nil {
		return nil, err
	}
	modelKey, err := secret.Read(settings.ModelKeyFile)
	if err != nil {
		return nil, err
	}
	claude, err := broker.Claude(broker.ClaudeURL, modelKey)
	if err != nil {
		return nil, err
	}
	active := control.Repositories{Fixed: settings.Repositories, Folder: settings.Control, Now: time.Now}
	return broker.Handler(app, active, claude), nil
}

// listen replaces the socket of an earlier run. Only the same user can use it.
func listen(path string) (net.Listener, error) {
	if err := os.Remove(path); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return nil, err
	}
	before := syscall.Umask(0o177) // counts from the first moment, unlike a later chmod
	defer syscall.Umask(before)
	return net.Listen("unix", path)
}
