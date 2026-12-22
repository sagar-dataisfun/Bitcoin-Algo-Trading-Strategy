FROM python:3.12-slim
WORKDIR /app
COPY engine.py market.py server.py dashboard.html ./
RUN mkdir /data && chown 10001:10001 /data
USER 10001
EXPOSE 8000
CMD ["python","server.py","--host","0.0.0.0","--db","/data/paper.sqlite3"]
