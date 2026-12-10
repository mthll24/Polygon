FROM postgres:16

USER root

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*

COPY start.sh /start.sh
COPY server.py /server.py
RUN chmod 755 /start.sh

EXPOSE 8080
ENTRYPOINT ["/start.sh"]
