# lifnaEnergy as a Home Assistant add-on. Home Assistant builds this on the
# device: it downloads the lifnaEnergy source at LIFNA_REF, builds the web app
# and runs the same server as the Docker image, with its database in /data
# (kept across restarts and included in Home Assistant backups).
ARG LIFNA_REF=main

# The full Node image already has curl, git and tar.
FROM node:22-bookworm AS source
ARG LIFNA_REF
WORKDIR /src
RUN curl -fsSL "https://codeload.github.com/Lifnaio/lifna-energy/tar.gz/${LIFNA_REF}" | tar xz --strip-components=1
WORKDIR /src/frontend
RUN npm ci --ignore-scripts && npm run build

FROM python:3.12-slim
LABEL io.hass.type="addon" io.hass.name="lifnaEnergy"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=source /src/backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=source /src/alembic.ini ./
COPY --from=source /src/backend ./backend
COPY --from=source /src/backend/static ./backend/static
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
