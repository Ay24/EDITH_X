FROM python:3.12-slim
WORKDIR /opt/edith
COPY deploy/office-requirements.txt .
RUN pip install --no-cache-dir -r office-requirements.txt && useradd --uid 10001 --create-home edith
COPY edith_x/interfaces/mcp/office.py edith_x/interfaces/mcp/office_ui.py ./
USER edith
WORKDIR /workspace
ENTRYPOINT ["python", "/opt/edith/office.py", "--root", "/workspace"]
CMD ["serve"]
