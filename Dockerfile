FROM python:3.12-slim

# git: the import reads commit ids from the class repo, `heftpilot spiegeln`
# commits and pushes (openssh-client); tzdata: local time (TZ=Europe/Berlin
# in compose.yaml) for times in mails; ffmpeg: sounds and videos for cards
# (medien.py: OGG/WAV → M4A, WebM → MP4); fonts-dejavu-core: the PDF „Zum
# Abschreiben“ (abschrift_pdf.py, umlauts, „ “ and −). upgrade: security
# fixes of Debian that the python image has not picked up yet (patch check
# 22.11.2026, zlib1g); build with --pull so this layer runs again
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends git openssh-client tzdata \
    ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 heftpilot

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[binaer]"

USER heftpilot
# class repo (read only) for the import
ENV HEFTPILOT_INHALTE=/inhalte
EXPOSE 8096
# no access log: a children's app, and sign-in links carry their token in the
# address (errors are still logged)
CMD ["uvicorn", "heftpilot_server.api:app", "--host", "127.0.0.1", "--port", "8096", \
     "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1", "--no-access-log"]
