import asyncio
from contextlib import asynccontextmanager
import logging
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


@router.post('/api/workbook')
async def workbook(file: UploadFile, mode: Literal['auto', 'digital', 'ocr', 'lines']='auto',
                   lang: str='eng', as_text: bool=False):
    data = await file.read(50 * 1024**2 + 1)
    if len(data) > 50 * 1024**2:
        raise HTTPException(413, 'Maximum PDF size is 50 MB.')
    if b'%PDF-' not in data[:1024]:
        raise HTTPException(400, 'Select a valid PDF file.')
    if lang != 'eng' and lang not in languages():
        raise HTTPException(400, 'Choose an installed OCR language.')
    try:
        content, pages, rows, scanned, empty = await run_worker(convert, data, mode, lang, as_text)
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
                    headers={'Content-Disposition': 'attachment; filename="converted.xlsx"',
                             'Cache-Control': 'no-store', 'X-Pages': str(pages), 'X-Rows': str(rows),
                             'X-OCR': str(len(scanned)), 'X-Empty': ', '.join(map(str, empty))})
