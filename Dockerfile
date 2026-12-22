FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --create-home goose && mkdir /app/data && chown goose /app/data
COPY goose/ goose/
COPY questions/ questions/
USER goose
VOLUME /app/data
CMD ["python", "-m", "goose"]
