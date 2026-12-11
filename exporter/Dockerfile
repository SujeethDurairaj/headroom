FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY exporter.py .
USER 65534
EXPOSE 9488
CMD ["python", "-u", "exporter.py"]
