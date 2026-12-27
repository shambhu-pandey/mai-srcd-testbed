# The recipe for the container: a small Linux with Python, the packages, and our code.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

WORKDIR /app
COPY requirements.txt .
# The CPU version of PyTorch is much smaller than the default one, which carries GPU files.
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu \
        "torch==2.11.0+cpu" -r requirements.txt

# A named user without admin rights. MONAI stops if the user has no name.
RUN useradd --uid 10001 --no-create-home app
COPY model.py server.py test_server.py ./
# APP_VERSION changes in every run. This is the "harmless code change" of Scenario 1.
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

USER 10001
EXPOSE 8000
CMD ["python", "server.py"]
