FROM python:3.12-bookworm
WORKDIR /TLE
RUN apt-get update && apt-get install -y --no-install-recommends \
    git libcairo2-dev libgirepository1.0-dev libpango1.0-dev pkg-config \
    gir1.2-pango-1.0 libjpeg-dev zlib1g-dev fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir poetry==2.2.1
ENV POETRY_VIRTUALENVS_IN_PROJECT=true
COPY poetry.lock pyproject.toml ./
RUN poetry install --only main --no-root --no-interaction
COPY tle ./tle
COPY extra/fonts.conf ./extra/fonts.conf
COPY run.sh ./
ENTRYPOINT ["bash", "/TLE/run.sh"]
