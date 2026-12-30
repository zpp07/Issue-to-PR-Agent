# Local, trusted Python 3.12 OpenHands test image. Build from stdin with --network=none.
FROM issue2pr-openhands:py312-63e73d8-tests
USER root
# func_timeout ships a Python 2 compatibility module with Python 2-only syntax.
RUN python -I -m compileall -q -j 2 -x '/func_timeout/py2_raise[.]py$' /usr/local/lib/python3.12/site-packages
USER 65532:65532
