import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import Annotated
from typing_extensions import TypedDict, NotRequired
from pydantic import Field, TypeAdapter, ValidationError
from fastapi.responses import FileResponse
import os
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Literal

import pytesseract
from fastapi import APIRouter, HTTPException, UploadFile, Response
from src.general import convert, sample

@asynccontextmanager
async def lifespan(app):
    global pool
    try:
        if os.getenv("RENDER"):
            # Start the isolated PDF worker before accepting the first upload.
            await run_worker(sample)
        yield
    finally:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
            pool = None


router = APIRouter(lifespan=lifespan)
# MuPDF requires process isolation from the electoral-roll worker threads.
pool = None


async def run_worker(func, *args):
    global pool
    if pool is None:
        pool = ProcessPoolExecutor(1 if os.getenv("RENDER") else 2, mp_context=multiprocessing.get_context('spawn'))
    try:
        return await asyncio.get_running_loop().run_in_executor(pool, func, *args)
    except BrokenProcessPool:
        pool = None
        raise HTTPException(503, 'Conversion worker stopped. Try a smaller document.')


@router.get('/api/languages')
def languages():
    try:
        return sorted(set(pytesseract.get_languages()) - {'osd', 'snum'})
    except (OSError, RuntimeError):
        return []


@router.get('/api/sample')
async def example():
    return Response(await run_worker(sample), media_type='application/pdf')


Coord = Annotated[int, Field(ge=0, le=8100)]
Word = tuple[Coord, Coord, Coord, Coord, Annotated[str, Field(max_length=1024)], int]
PageWords = Annotated[list[Word], Field(max_length=12000)]
CardLines = Annotated[list[Annotated[str, Field(max_length=512)]], Field(min_length=2, max_length=20)]


class GridCard(TypedDict):
    lines: CardLines
    alternate: NotRequired[CardLines]
    glyphs: NotRequired[Annotated[list[tuple[Annotated[str, Field(max_length=128)],
                                             Annotated[int, Field(ge=0, le=100)]]],
                                  Field(min_length=5, max_length=5)]]
    deleted: bool


class GridPage(TypedDict):
    deletions: NotRequired[bool]
    cards: Annotated[list[GridCard], Field(min_length=1, max_length=100)]


Scans = TypeAdapter(Annotated[list[PageWords | GridPage | None], Field(min_length=1, max_length=300)])


@router.get('/static/engines/{asset}')
def engine_file(asset: str):
    root = Path(__file__).resolve().parents[1] / 'static' / 'engines'
    if Path(asset).name != asset or not (root / asset).is_file():
        raise HTTPException(404)
    headers = {'Cache-Control': 'public, max-age=86400'}
    if asset.endswith(('.wasm', '.traineddata')) and (root / (asset+'.gz')).is_file():
        headers['Content-Encoding'] = 'gzip'
        mime = 'application/wasm' if asset.endswith('.wasm') else 'application/octet-stream'
        return FileResponse(root / (asset+'.gz'), media_type=mime, headers=headers)
    return FileResponse(root / asset, headers=headers)


@router.post('/api/workbook')
async def workbook(file: UploadFile | None = None, scans: UploadFile | None = None,
                   mode: Literal['auto', 'digital', 'ocr', 'lines']='auto',
                   lang: str='eng', as_text: bool=False):
    recognized = None
    if scans is not None:
        raw = await scans.read(16 * 1024**2 + 1)
        if len(raw) > 16 * 1024**2:
            raise HTTPException(413, 'Too much text. Split the PDF into smaller parts.')
        try:
            recognized = Scans.validate_json(raw, strict=True)
        except ValidationError:
            raise HTTPException(400, 'Invalid scan data.')
        if any(x1 <= x0 or y1 <= y0 for page in recognized if isinstance(page, list)
               for x0, y0, x1, y1, _, _ in page):
            raise HTTPException(400, 'Invalid scan coordinates.')
    data = None
    if file is not None:
        data = await file.read(50 * 1024**2 + 1)
        if len(data) > 50 * 1024**2:
            raise HTTPException(413, 'Maximum PDF size is 50 MB.')
        if b'%PDF-' not in data[:1024]:
            raise HTTPException(400, 'Select a valid PDF file.')
    elif recognized is None:
        raise HTTPException(400, 'Select a PDF file.')
    if lang != 'eng' and lang not in languages():
        raise HTTPException(400, 'Choose an installed OCR language.')
    try:
        content, pages, rows, scanned, empty, stats = await run_worker(
            convert, data, mode, lang, as_text, recognized, True)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except (RuntimeError, OSError):
        raise HTTPException(422, 'Could not read this PDF. Check the file and OCR installation.')
    except Exception:
        logging.exception('Workbook conversion failed')
        raise HTTPException(422, 'Could not convert this PDF. Check for corruption or try text lines.')
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={**stats, 'Content-Disposition': 'attachment; filename="converted.xlsx"',
                             'Cache-Control': 'no-store', 'X-Pages': str(pages), 'X-Rows': str(rows),
                             'X-OCR': str(len(scanned)), 'X-Empty': ', '.join(map(str, empty))})
