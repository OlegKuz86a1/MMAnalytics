FROM golang:1.25-bookworm AS build
WORKDIR /src
RUN git clone --single-branch --depth=1 --branch RELEASE.2025-10-15T17-29-55Z https://github.com/minio/minio.git . && \
    test "$(git rev-parse HEAD)" = "9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a"
ENV CGO_ENABLED=0
RUN go build -mod=readonly -trimpath -ldflags "$(go run buildscripts/gen-ldflags.go)" -o /out/minio .
COPY provision.go ./mma-provision/main.go
RUN go build -mod=readonly -trimpath -o /out/provision ./mma-provision && go mod verify

FROM debian:bookworm-slim
COPY --from=build /out/ /usr/local/bin/
COPY --from=build /src/LICENSE /usr/share/doc/minio/LICENSE
RUN mkdir /data && chown 10001:10001 /data
ENV HOME=/tmp
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/minio"]
