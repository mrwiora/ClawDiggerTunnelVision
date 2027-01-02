# @relation(DEL-004, scope=file)
# One small image for each program in Go: docker build -f deploy/go.Dockerfile --build-arg PROGRAM=clawdigger-webhook .
# It holds the program and the certificates, no shell and nothing else. Only the coordinator needs git as well:
# docker build -f deploy/go.Dockerfile --target coordinator .

FROM --platform=$BUILDPLATFORM golang:1.27.5@sha256:3e9fdd830830e9c6005d172aefd8a14aa1fd193c9975c6cb244b7810173f6d1a AS build
WORKDIR /source
COPY go.mod go.su[m] ./
RUN go mod download
COPY cmd cmd
COPY internal internal
ARG PROGRAM=clawdigger-coordinator TARGETOS TARGETARCH
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -trimpath -ldflags="-s -w" -o /out/program "./cmd/${PROGRAM:?}" \
    && mkdir -p /out/folders/wake /out/folders/run/broker \
    && cd /out && mkdir -p of-coordinator/data of-coordinator/mirrors of-coordinator/lists of-coordinator/wake \
        of-coordinator/run/desk/web of-coordinator/run/desk/api of-coordinator/run/desk/broker

FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS coordinator
RUN apk add --no-cache ca-certificates git tzdata
COPY --from=build --chown=10001:10001 /out/of-coordinator/ /
COPY --from=build /out/program /program
ENV HOME=/tmp
USER 10001:10001
ENTRYPOINT ["/program"]

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/
# A new volume takes over the owner of the folder in the image.
COPY --from=build --chown=10001:10001 /out/folders/ /
COPY --from=build /out/program /program
USER 10001:10001
ENTRYPOINT ["/program"]
