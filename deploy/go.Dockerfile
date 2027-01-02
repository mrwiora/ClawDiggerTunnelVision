# @relation(DEL-004, scope=file)
# One small image for each program in Go: docker build -f deploy/go.Dockerfile --build-arg PROGRAM=clawdigger-webhook .
# It holds the program and the certificates, no shell and nothing else.

FROM --platform=$BUILDPLATFORM golang:1.27.5@sha256:3e9fdd830830e9c6005d172aefd8a14aa1fd193c9975c6cb244b7810173f6d1a AS build
WORKDIR /source
COPY go.mod go.su[m] ./
RUN go mod download
COPY cmd cmd
COPY internal internal
ARG PROGRAM TARGETOS TARGETARCH
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -trimpath -ldflags="-s -w" -o /out/program "./cmd/${PROGRAM:?}" \
    && mkdir -p /out/folders/wake /out/folders/run/broker

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/
# A new volume takes over the owner of the folder in the image.
COPY --from=build --chown=10001:10001 /out/folders/ /
COPY --from=build /out/program /program
USER 10001:10001
ENTRYPOINT ["/program"]
