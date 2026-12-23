FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

# Copy project files
COPY pyproject.toml .
COPY README.md .
COPY edith_x/ edith_x/
COPY apprentice/ apprentice/

# Install dependencies
RUN pip install --no-cache-dir .
RUN useradd --uid 10001 --create-home edith && \
    install -d -o edith -g edith /app/storage /app/artifacts
USER edith

# Expose ports
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/edith/v1/health', timeout=5)"

CMD exec uvicorn edith_x.interfaces.rest.combined:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
