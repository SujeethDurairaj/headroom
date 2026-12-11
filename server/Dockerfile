FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
RUN mkdir /data && chown 65534 /data
USER 65534
EXPOSE 8080
CMD ["python", "-u", "server.py"]
