"""The web interface: plain HTML, CSS and JavaScript that calls the same API as everyone else."""

from pathlib import Path

from fastapi import APIRouter, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

WEB = Path(__file__).parent.parent / "web"

# Drafts and issues are untrusted text. The page only ever shows them as text, and if that ever
# went wrong, this tells the browser to run no script but ours and to contact no other server.
# frame-ancestors stops another site from hiding the page under its own and stealing a click.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}

router = APIRouter()


class CheckedStaticFiles(StaticFiles):
    """The browser asks each time if a file changed, so an update never mixes old and new."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


static_files = CheckedStaticFiles(directory=WEB)


@router.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB / "index.html", headers=PAGE_HEADERS)
