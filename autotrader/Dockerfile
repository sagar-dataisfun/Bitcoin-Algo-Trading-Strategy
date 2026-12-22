FROM python:3.12-slim
WORKDIR /app
COPY autotrader/followers.py autotrader/alerts.py autotrader/engine.py autotrader/market.py autotrader/research.py autotrader/server.py autotrader/dashboard.html /app/autotrader/
COPY btc_4h_data_2018_to_2024-2024-12-10.csv /app/
RUN mkdir /data && chown 10001:10001 /data
USER 10001
EXPOSE 8000
CMD ["python","autotrader/server.py","--host","0.0.0.0","--db","/data/paper.sqlite3"]
