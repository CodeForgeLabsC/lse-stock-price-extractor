# The official Playwright image already carries the system libraries Chromium
# needs, which is the fiddly part of running a browser in a container. The tag
# tracks the Playwright version resolved by pyproject.toml.
FROM mcr.microsoft.com/playwright/python:v1.61.0-noble

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Only what the package needs to build and run — no local caches, virtualenvs,
# generated output or debugging artifacts (see .dockerignore).
COPY pyproject.toml README.md ./
COPY src ./src

# Install the application, then make sure the browser binary matches the
# Playwright version pip actually resolved rather than assuming the image's.
RUN pip install --no-cache-dir . \
    && python -m playwright install chromium

# Mount points for the client's watchlist and the generated result.
RUN mkdir -p /data/input /data/output /app/artifacts \
    && chown -R pwuser:pwuser /data /app/artifacts

# The base image provides an unprivileged user; the browser does not need root.
USER pwuser

ENTRYPOINT ["python", "-m", "lse_stock_extractor"]
CMD ["--help"]
