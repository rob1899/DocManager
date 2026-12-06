import uvicorn

from . import console

if __name__ == "__main__":
    console.setup()
    # access_log=False: the browser polls the API constantly, and a wall of "GET /api/..." lines
    # hides what matters. Scan, OCR and backup progress are logged by console.info instead.
    uvicorn.run("docmanager.main:app", host="127.0.0.1", port=8765, access_log=False)
