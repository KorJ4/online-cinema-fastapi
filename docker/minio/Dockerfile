# The minio/minio image is no longer published on Docker Hub,
# so MinIO is installed from the Alpine package repository instead.
FROM alpine:3.22

RUN apk add --no-cache minio curl

ENTRYPOINT ["minio"]
