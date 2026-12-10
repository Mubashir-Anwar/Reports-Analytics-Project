# Third-party licences

Analysis itself is under the GNU AGPL-3.0 ([LICENSE](LICENSE)) or a commercial licence
([COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)). It is built with the packages below, each under its own licence,
which stays in force. The full text of each is inside the package (`*.dist-info` in the image's `/opt/venv`).

Made by `python tools/third_party_licenses.py` from what each package states about itself; it is a list, not legal advice.

## Python packages

| Package | Version | Licence |
|---|---|---|
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| asn1crypto | 1.5.1 | MIT License |
| bcrypt | 5.0.0 | Apache Software License |
| boto3 | 1.44.12 | Apache-2.0 |
| botocore | 1.44.12 | Apache-2.0 |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| colorlog | 6.12.0 | MIT License |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| defusedxml | 0.7.1 | Python Software Foundation License |
| dnspython | 2.9.2 | ISC |
| duckdb | 2.0.1 | MIT License |
| et-xmlfile | 2.0.0 | MIT License |
| fastapi | 0.165.0 | MIT |
| filelock | 4.3.1 | MIT |
| flatbuffers | 25.12.19 | Apache Software License |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| h11 | 0.16.0 | MIT License |
| httptools | 0.9.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| invoke | 3.0.3 | BSD-2-Clause |
| jmespath | 1.1.0 | MIT License |
| joblib | 1.6.0 | BSD-3-Clause |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| omegaconf | 2.4.0 | BSD License |
| onnxruntime | 1.32.0 | MIT License |
| opencv-python-headless | 5.1.0.95 | Apache Software License |
| openpyxl | 3.1.5 | MIT License |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| oracledb | 26.2.0 | UPL-1.0 OR Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pandas | 3.1.1 | BSD-3-Clause |
| paramiko | 5.1.0 | LGPL-2.1 |
| pdfminer-six | 20260107 | MIT |
| pdfplumber | 0.11.11 | MIT License |
| pillow | 13.0.0 | MIT-CMU |
| platformdirs | 4.14.8 | MIT |
| protobuf | 7.36.2 | 3-Clause BSD License |
| psycopg-binary | 3.3.9 | LGPL-3.0-only |
| psycopg | 3.3.9 | LGPL-3.0-only |
| pyclipper | 1.4.0 | MIT License |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic-core | 2.50.5 | MIT |
| pydantic | 2.14.4 | MIT |
| pyjwt | 2.15.1 | MIT |
| pymongo | 4.20.2 | Apache-2.0 |
| pymssql | 2.4.6 | GNU LESSER GENERAL PUBLIC LICENSE |
| pymysql | 1.2.4 | MIT |
| pynacl | 1.6.2 | Apache Software License |
| pyodbc | 5.5.0 | MIT-0 |
| pyopenssl | 26.4.0 | Apache Software License |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-dateutil | 2.9.0.post0 | BSD License, Apache Software License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| pytz | 2026.6 | MIT License |
| pyyaml | 6.0.4 | MIT License |
| rapidocr | 3.10.0 | Apache-2.0 |
| redis | 7.4.1 | MIT |
| reportlab | 5.1.2 | BSD License |
| requests | 2.34.2 | Apache Software License |
| s3transfer | 0.19.3 | Apache Software License |
| scikit-learn | 1.9.1 | BSD-3-Clause |
| scipy | 1.18.1 | BSD License |
| shapely | 2.2.0 | BSD-3-Clause |
| six | 1.17.0 | MIT License |
| snowflake-connector-python | 4.8.1 | Apache Software License |
| sortedcontainers | 2.4.0 | Apache Software License |
| sqlalchemy | 2.1.9 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| threadpoolctl | 3.8.0 | BSD-3-Clause |
| tomlkit | 0.15.3 | MIT |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| tzdata | 2026.6 | Apache-2.0 |
| uharfbuzz | 0.57.0 | Apache License 2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| watchfiles | 1.3.0 | MIT License |
| websockets | 17.4 | BSD-3-Clause |

## Web packages (in the pages the browser loads)

| Package | Version | Licence |
|---|---|---|
| echarts | 6.1.0 | Apache-2.0 |
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| scheduler | 0.28.0 | MIT |
| tslib | 2.3.0 | 0BSD |
| world-atlas | 2.0.2 | ISC |
| zrender | 6.1.0 | BSD-3-Clause |

## Other

| What | Licence |
|---|---|
| Noto Naskh Arabic (font, in the Docker image) | SIL Open Font License 1.1 |
| Python, Debian packages (base of the Docker image) | PSF-2.0 and the licences in /usr/share/doc of the image |
