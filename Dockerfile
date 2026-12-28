FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY trash_bot.py range_command.py bulk_delete.py ./

# Run as an ordinary user. /data holds the log and previews (see compose.yaml).
RUN useradd --create-home bot && mkdir /data && chown bot /data
ENV DATA_DIR=/data
VOLUME /data
USER bot

CMD ["python", "trash_bot.py"]
