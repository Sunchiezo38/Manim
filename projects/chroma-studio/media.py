"""Local file I/O and streaming, alpha-aware image/video export."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
import io
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile

from PIL import Image, ImageCms, ImageOps

from matting import Settings, matte, select_key

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

PHOTOS = {'.jpg','.jpeg','.png','.webp','.bmp','.tif','.tiff','.heic','.heif','.avif','.gif','.apng'}
FILMS = {'.mp4','.mov','.mkv','.webm','.avi','.m4v','.mts','.m2ts','.ts','.mpg','.mpeg','.3gp'}
PHOTO_FORMATS = ('auto','png','webp','tiff','jpg')
VIDEO_FORMATS = ('auto','mov','webm','mkv','mp4')
WIN = {'creationflags': getattr(sp, 'CREATE_NO_WINDOW', 0)}


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Source:
    path: Path
    kind: str
    rate: Fraction = Fraction(25)
    duration: float = 0
    decoder: tuple = ()
    count: int = 0


@lru_cache(maxsize=1)
def ffmpeg():
    binary = os.getenv('CHROMA_FFMPEG')
    if binary:
        return binary
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError) as e:
        system_binary = shutil.which('ffmpeg')
        if system_binary:
            return system_binary
        raise RuntimeError('Для видео нужен FFmpeg. Запустите START_WINDOWS.cmd для установки.') from e


def inspect_file(path):
    p = Path(path).resolve()
    ext = p.suffix.lower()
    if ext in PHOTOS:
        with Image.open(p) as im:
            if ext in {'.gif','.webp','.apng','.png'} and getattr(im, 'is_animated', False):
                start = int(bool(im.info.get('default_image', False)))
                duration = 0
                for k in range(start, im.n_frames):
                    im.seek(k)
                    duration += frame_ms(im)
                return Source(p, 'animation', Fraction(25), duration/1000, count=im.n_frames-start)
            return Source(p, 'photo')
    if ext not in FILMS:
        raise ValueError('Расширение файла не поддерживается. Список форматов есть в инструкции.')
    cmd = [ffmpeg(), '-hide_banner', '-nostdin', '-i', str(p), '-map', '0:V:0', '-an',
           '-frames:v', '1', '-vf', 'scale=2:2', '-pix_fmt', 'yuv420p', '-f', 'yuv4mpegpipe', 'pipe:1']
    result = sp.run(cmd, stdout=sp.PIPE, stderr=sp.PIPE, **WIN)
    log = result.stderr.decode('utf8', 'replace')
    match = re.search(rb' F(\d+):(\d+)', result.stdout.partition(b'\n')[0])
    if result.returncode or not match:
        raise ValueError('Не удалось прочитать видеодорожку.\n' + log[-1200:])
    rate = Fraction(int(match[1]), int(match[2]))
    if rate <= 0 or rate > 480:
        raise ValueError('Необычная частота видеопотока: ' + str(rate))
    m = re.search(r'Duration: (\d+):(\d+):([\d.]+)', log)
    duration = 3600*int(m[1]) + 60*int(m[2]) + float(m[3]) if m else 0
    stream = next((line for line in log.splitlines() if 'Video: ' in line and 'attached pic' not in line), '')
    decoder = ()
    if re.search(r'Video: vp[89]\b', stream):
        decoder = ('-c:v', 'libvpx-vp9' if 'Video: vp9' in stream else 'libvpx')
    return Source(p, 'video', rate, duration, decoder)


def frame_ms(im):
    # The WebP plugin populates duration and timestamp while decoding the frame.
    im.load()
    return max(1, int(round(im.info.get('duration', 100) or 100)))


def image_at(source, seconds=0):
    if source.kind == 'video':
        start = min(max(0., seconds), max(0., source.duration - 1/float(source.rate)))
        with tempfile.TemporaryFile() as log:
            proc = open_decoder(source, log, seek=start, single=True)
            try:
                im = read_pam(proc.stdout)
                rc = proc.wait()
                if im is None or rc:
                    raise RuntimeError('Не удалось прочитать кадр. ' + log_tail(log))
                return im
            finally:
                end_process(proc)
    with Image.open(source.path) as im:
        if source.kind == 'animation':
            ms = 0
            for k in range(int(bool(im.info.get('default_image', False))), im.n_frames):
                im.seek(k)
                ms += frame_ms(im)
                if ms > seconds * 1000:
                    break
        oriented = ImageOps.exif_transpose(im)
        rgba = oriented.convert('RGBA')
        profile = oriented.info.get('icc_profile')
        if profile:
            try:
                src_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile))
                pixels = oriented if oriented.mode in ('RGB', 'CMYK', 'LAB') else rgba.convert('RGB')
                srgb = ImageCms.profileToProfile(pixels, src_profile, ImageCms.createProfile('sRGB'),
                                                 outputMode='RGB')
                srgb.putalpha(rgba.getchannel('A'))
                return srgb
            except (ImageCms.PyCMSError, ValueError, OSError):
                pass
        return rgba


def open_decoder(source, log, seek=0, single=False):
    cmd = [ffmpeg(), '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '4', *source.decoder]
    if seek > 0:
        cmd += ['-ss', f'{seek:.6f}']
    cmd += ['-i', str(source.path), '-map', '0:V:0', '-an', '-sn', '-dn']
    filters = ["scale=w='max(1,round(iw*if(gt(sar,0),sar,1)))':h=ih", 'setsar=1']
    if single:
        cmd += ['-frames:v', '1']
    else:
        filters.append(f'fps=fps={source.rate}:start_time=0:round=near')
    cmd += ['-filter_threads','2','-vf', ','.join(filters), '-threads', '2', '-f', 'image2pipe',
            '-c:v', 'pam', '-pix_fmt', 'rgba', 'pipe:1']
    return sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=log, **WIN)


def read_pam(stream):
    header = stream.readline(16)
    if not header:
        return None
    if header != b'P7\n':
        raise ValueError('Повреждён заголовок кадра FFmpeg.')
    info = {}
    for _ in range(16):
        line = stream.readline(128).strip()
        if line == b'ENDHDR':
            break
        if not line:
            raise ValueError('Неполный заголовок кадра FFmpeg.')
        k, v = line.split(maxsplit=1)
        info[k] = v
    w, h = int(info[b'WIDTH']), int(info[b'HEIGHT'])
    if info.get(b'DEPTH') != b'4' or info.get(b'MAXVAL') != b'255' or min(w,h) < 1:
        raise ValueError('Неподдерживаемый формат кадра FFmpeg.')
    pixels = stream.read(w*h*4)
    if len(pixels) != w*h*4:
        raise OSError('Декодирование прервано посередине кадра.')
    return Image.frombytes('RGBA', (w, h), pixels)


def log_tail(log):
    log.seek(0, 2)
    log.seek(max(0, log.tell()-2400))
    return log.read().decode('utf8', 'replace').strip()


def end_process(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.kill()
    if proc.stdin and not proc.stdin.closed:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
    if proc.stdout:
        proc.stdout.close()
    proc.wait()


def animation_frames(src):
    # Frame-centre sampling preserves the overall animation timeline to one frame.
    with Image.open(src.path) as im:
        elapsed = 0
        written = 0
        for i in range(int(bool(im.info.get('default_image', False))), im.n_frames):
            im.seek(i)
            elapsed += frame_ms(im)
            target = (elapsed * int(src.rate) + 500)//1000
            if i == im.n_frames-1:
                target = max(target, 1)
            if target > written:
                yield im.convert('RGBA'), target - written
                written = target


def output_format(src, value):
    options = PHOTO_FORMATS if src.kind == 'photo' else VIDEO_FORMATS
    if value not in options:
        raise ValueError('Этот формат не подходит выбранному файлу.')
    if value != 'auto':
        return value
    ext = src.path.suffix.lower().lstrip('.')
    if src.kind == 'photo':
        return {'png':'png','webp':'webp','tiff':'tiff','tif':'tiff'}.get(ext,'png')
    return ext if ext in ('mov','webm','mkv') else 'mov'


def flatten(im, color):
    result = Image.new('RGB', im.size, color)
    result.paste(im, mask=im.getchannel('A'))
    return result


def codec_args(fmt):
    return {
        'mov':['-c:v','prores_ks','-profile:v','4444','-pix_fmt','yuva444p10le','-alpha_bits','16',
               '-c:a','pcm_s16le'],
        'webm':['-c:v','libvpx-vp9','-pix_fmt','yuva420p','-b:v','0','-crf','16','-auto-alt-ref','0',
                '-row-mt','1','-deadline','good','-cpu-used','4','-c:a','libopus','-b:a','160k'],
        'mkv':['-c:v','ffv1','-level','3','-pix_fmt','bgra','-c:a','flac'],
        'mp4':['-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-c:v','libx264','-crf','17','-preset','fast',
               '-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart'],
    }[fmt]


def keyed_frames(frames, cfg, is_cancelled):
    """Bound work in flight and return original display order to the encoder."""
    key = cfg.key
    pool = None
    pending = deque()
    try:
        for im, repeats in frames:
            if is_cancelled():
                raise Cancelled()
            if pool is None:
                pixels = im.width * im.height
                slots = 3 if pixels <= 2_200_000 else (2 if pixels <= 5_000_000 else 1)
                slots = min(slots, max(1, (os.cpu_count() or 2)//2))
                pool = ThreadPoolExecutor(max_workers=slots, thread_name_prefix='matte')
            if key is None:
                key = select_key(im)
            future = pool.submit(matte, im, cfg, key) if key else None
            pending.append((future, im if future is None else None, repeats))
            if len(pending) >= slots:
                ready, original, count = pending.popleft()
                yield (ready.result() if ready else original), count
        while pending:
            ready, original, count = pending.popleft()
            if is_cancelled():
                raise Cancelled()
            yield (ready.result() if ready else original), count
    finally:
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)


def write_video(src, tmp, fmt, cfg, color, on_progress, is_cancelled):
    dec = enc = prepared = None
    with tempfile.TemporaryFile() as dec_log, tempfile.TemporaryFile() as enc_log:
        try:
            if src.kind == 'animation':
                frames = animation_frames(src)
            else:
                dec = open_decoder(src, dec_log)
                frames = ((im, 1) for im in iter(lambda: read_pam(dec.stdout), None))
            n = 0
            prepared = keyed_frames(frames, cfg, is_cancelled)
            for im, repeats in prepared:
                if is_cancelled():
                    raise Cancelled()
                if enc is None:
                    size = im.size
                    cmd = [ffmpeg(), '-nostdin','-y','-hide_banner','-loglevel','error','-f','rawvideo',
                           '-pix_fmt','rgba','-s:v',f'{im.width}x{im.height}','-framerate',str(src.rate),
                           '-i','pipe:0']
                    if src.kind == 'video':
                        cmd += ['-i',str(src.path),'-map','0:v:0','-map','1:a:0?', '-af',
                                'aresample=async=1:first_pts=0']
                    else:
                        cmd += ['-map','0:v:0','-an']
                    cmd += ['-filter_threads','2','-threads:v','4',*codec_args(fmt),str(tmp)]
                    enc = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=enc_log, **WIN)
                if im.size != size:
                    raise ValueError('Разрешение изменилось внутри видео. Разделите его на клипы.')
                if fmt == 'mp4':
                    im = flatten(im, color).convert('RGBA')
                raw = im.tobytes()
                for _ in range(repeats):
                    if is_cancelled():
                        raise Cancelled()
                    enc.stdin.write(raw)
                    n += 1
                on_progress(n / float(src.rate), src.duration)
            if dec is not None and dec.wait():
                raise RuntimeError('Ошибка чтения видео. ' + log_tail(dec_log))
            if enc is None:
                raise ValueError('В файле нет декодируемых кадров.')
            enc.stdin.close()
            if enc.wait():
                raise RuntimeError('Ошибка записи видео. ' + log_tail(enc_log))
        except (BrokenPipeError, OSError) as exc:
            if enc and enc.poll() is not None:
                raise RuntimeError('Ошибка кодирования. ' + log_tail(enc_log)) from exc
            raise
        finally:
            if prepared is not None:
                prepared.close()
            end_process(dec)
            end_process(enc)


def publish(tmp, folder, stem, suffix):
    # No source or earlier export is ever replaced, even by a second running instance.
    for i in range(1, 100000):
        tail = '' if i == 1 else f'_{i}'
        dest = folder / f'{stem}_cut{tail}.{suffix}'
        try:
            with dest.open('xb'):
                pass
        except FileExistsError:
            continue
        try:
            os.replace(tmp, dest)
            return dest
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
    raise FileExistsError('Не удалось подобрать свободное имя результата.')


def export(src, folder, fmt='auto', cfg=Settings(), color='#ffffff',
           on_progress=lambda done, total: None, is_cancelled=lambda: False):
    folder = Path(folder)
    fmt = output_format(src, fmt)
    fd, name = tempfile.mkstemp(prefix='.chroma-', suffix='.'+fmt, dir=folder)
    os.close(fd)
    tmp = Path(name)
    try:
        if is_cancelled():
            raise Cancelled()
        if src.kind == 'photo':
            cut = matte(image_at(src), cfg)
            if fmt == 'jpg':
                flatten(cut, color).save(tmp, quality=96, subsampling=0)
            elif fmt == 'webp':
                cut.save(tmp, lossless=True, method=4)
            elif fmt == 'tiff':
                cut.save(tmp, compression='tiff_adobe_deflate')
            else:
                cut.save(tmp, compress_level=5)
        else:
            write_video(src, tmp, fmt, cfg, color, on_progress, is_cancelled)
        if is_cancelled():
            raise Cancelled()
        return publish(tmp, folder, src.path.stem, fmt)
    finally:
        tmp.unlink(missing_ok=True)
