FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 optimus

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY optimusai ./optimusai
RUN pip install --no-cache-dir .

USER optimus
ENV OPTIMUSAI_HOME=/home/optimus/.optimusai \
    OPTIMUSAI_API_HOST=0.0.0.0
VOLUME /home/optimus/.optimusai
EXPOSE 8765
# L'API écoute sur 0.0.0.0 dans le conteneur : OPTIMUSAI_API_TOKEN est obligatoire (voir docker-compose.yml)
CMD ["optimusai"]
