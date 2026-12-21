FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends asterisk \
    && rm -rf /var/lib/apt/lists/*
COPY pjsip.conf.template extensions.conf /etc/asterisk/
EXPOSE 5060/udp 10000-10100/udp
CMD ["asterisk", "-f"]
