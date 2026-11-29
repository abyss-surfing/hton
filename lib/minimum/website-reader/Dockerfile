FROM docker.io/library/debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ca-certificates git openssh-client \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 website-archive /usr/local/bin/hetaira-website-archive
WORKDIR /tmp
ENTRYPOINT ["/usr/local/bin/hetaira-website-archive"]
