FROM golang:1.26-alpine AS builder

WORKDIR /build
COPY go.mod ./
COPY main.go ./

RUN CGO_ENABLED=0 GOOS=linux go build -o perfsense-agent .

FROM alpine:3.22

WORKDIR /app
COPY --from=builder /build/perfsense-agent /usr/local/bin/perfsense-agent

EXPOSE 9100

ENTRYPOINT ["perfsense-agent"]
