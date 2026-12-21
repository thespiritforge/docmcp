# Base and package index are overridable to use the bank's mirrors (Artifactory).
ARG BASE_IMAGE=registry.access.redhat.com/ubi9/python-312:latest
FROM ${BASE_IMAGE}

ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    DOCMCP_CONFIG=/etc/docmcp/docmcp.yaml

USER 0
WORKDIR /opt/docmcp
COPY requirements.lock pyproject.toml README.md ./
COPY src ./src
RUN pip install --require-hashes -r requirements.lock \
 && pip install --no-deps . \
 && mkdir -p /var/lib/docmcp /etc/docmcp \
 && chgrp -R 0 /var/lib/docmcp \
 && chmod -R g=u /var/lib/docmcp

# OpenShift runs the container with an arbitrary UID in group 0.
USER 1001
VOLUME /var/lib/docmcp
EXPOSE 8080
HEALTHCHECK NONE
ENTRYPOINT ["docmcp"]
CMD ["serve"]
