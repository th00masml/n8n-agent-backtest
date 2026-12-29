FROM python:3.12-slim

COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN pip install --no-cache-dir /src

# The tool keeps its files in .backtest in the working directory. Mount a folder here.
WORKDIR /data
ENTRYPOINT ["n8n-agent-backtest"]
