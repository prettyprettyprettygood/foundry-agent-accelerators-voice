# Build from the accelerator's root folder, because the scenarios are next to src: docker build -f src/api/Dockerfile .
# Pinned by digest; Dependabot proposes updates.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS scenario
WORKDIR /all
COPY scenarios ./
RUN mkdir /active && cp -r ACTIVE team.py $(tr , ' ' <ACTIVE) /active

FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
WORKDIR /app
COPY src/api/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --no-create-home app
COPY src/api ./src/api
COPY --from=scenario /active ./scenarios
USER 10001
ENV PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8080
EXPOSE 8080
CMD ["python", "src/api/app.py"]
