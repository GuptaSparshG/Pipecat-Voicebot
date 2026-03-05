# pipecat-websocket-bot
### Development Mode
```bash
uvicorn src.audioconnector.main:app --reload
```

### Production Mode
```bash
uvicorn src.audioconnector.main:app --host 0.0.0.0 --port 8080
## Docker

To build and run with Docker:

1. Build the image:
   ```bash
   docker build -t pipecat-server .
   ```

2. Run the container:
   ```bash
   docker run -p 7860:7860 --env-file .env pipecat-server
   ```

Make sure to provide the necessary environment variables via `--env-file` or `-e` flags.
