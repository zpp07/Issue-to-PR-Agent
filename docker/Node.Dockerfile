FROM node:24-alpine
WORKDIR /opt/runner
RUN npm install --ignore-scripts --no-audit --no-fund --fetch-retries=1 --fetch-timeout=45000 jest@30.2.0 vitest@3.2.6 \
    && mv node_modules /node_modules && npm cache clean --force
USER 65532:65532
WORKDIR /workspace
