# Built from the repository's root, so that the page for a browser (relay/web.py) has the app's own code beside it:
#
#   fly deploy --config relay/fly.toml --dockerfile relay/Dockerfile --ha=false
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir cryptography==51.0.1
COPY relay/server.py relay/web.py relay/admin.html /app/
COPY coteam3/ /app/coteam3/
ENV RELAY_DATA=/data
VOLUME /data
EXPOSE 8787
CMD ["python3", "/app/server.py", "--host", "0.0.0.0", "--port", "8787"]
