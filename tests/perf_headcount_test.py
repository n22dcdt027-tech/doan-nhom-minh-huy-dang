"""Do FPS, do chinh xac dem nguoi va do on dinh khi chay dai.

Chay:
    python tests/perf_headcount_test.py --images tests/data/headcount --labels tests/data/headcount/labels.json

Du lieu: thu muc anh va tep labels.json dang {ten_anh: so_nguoi_that}.
Script do ba phan: FPS suy luan (YOLO dem nguoi + pipeline khuon mat), do chinh xac
dem nguoi tren bo anh co nhan, va do on dinh khi chay lap trong N phut.
"""
import argparse, csv, json, os, statistics, sys, time
from datetime import datetime

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
sys.path.insert(0, os.path.join(root, 'src'))
import cv2
import numpy as np

def load_yolo(path):
    from ultralytics import YOLO
    model = YOLO(path)
    return model

def predict_count(model, path, conf, imgsz):
    r = model.predict(path, conf=conf, imgsz=imgsz, verbose=False)[0]
    return int(len(r.boxes)) if r.boxes is not None else 0

def measure_fps(model, paths, frames, conf, imgsz):
    lat = []
    for i in range(frames):
        p = paths[i % len(paths)]
        t = time.perf_counter()
        model.predict(p, conf=conf, imgsz=imgsz, verbose=False)
        lat.append(time.perf_counter() - t)
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))]
    return {
        'frames': frames,
        'mean_ms': round(1000 * statistics.mean(lat), 2),
        'median_ms': round(1000 * statistics.median(lat), 2),
        'p95_ms': round(1000 * p95, 2),
        'fps': round(1.0 / statistics.mean(lat), 2),
    }

def measure_face_fps(faces_dir, frames):
    from face_engine import FaceEngine
    fe = FaceEngine(threshold=0.55)
    paths = []
    for root, _, files in os.walk(faces_dir):
        for f in files:
            if f.lower().endswith(('.jpg', '.jpeg', '.png')):
                paths.append(os.path.join(root, f))
    if not paths:
        return None
    lat_det, lat_emb = [], []
    for i in range(frames):
        img = cv2.imread(paths[i % len(paths)])
        t = time.perf_counter()
        faces = fe.process_frame(img)
        lat_det.append(time.perf_counter() - t)
        if faces:
            face = fe.select_primary_face(faces)
            t = time.perf_counter()
            fe.extract_embedding(img, face.get('landmarks'))
            lat_emb.append(time.perf_counter() - t)
    tot = [a + b for a, b in zip(lat_det[:len(lat_emb)], lat_emb)]
    return {
        'frames': frames,
        'detect_ms_mean': round(1000 * statistics.mean(lat_det), 2),
        'embed_ms_mean': round(1000 * statistics.mean(lat_emb), 2) if lat_emb else None,
        'pipeline_ms_mean': round(1000 * statistics.mean(tot), 2) if tot else None,
        'pipeline_fps': round(1.0 / statistics.mean(tot), 2) if tot else None,
    }

def headcount_accuracy(model, images, labels, conf, imgsz):
    rows = []
    for name in sorted(labels):
        path = None
        for ext in ('', '.jpg', '.jpeg', '.png'):
            p = os.path.join(images, name + ext)
            if os.path.exists(p):
                path = p; break
        if path is None:
            print('thieu anh', name); continue
        pred = predict_count(model, path, conf, imgsz)
        true = int(labels[name])
        rows.append({'image': os.path.basename(path), 'true': true, 'pred': pred, 'error': pred - true})
    if not rows:
        return None
    errs = [abs(r['error']) for r in rows]
    return {
        'images': len(rows),
        'mae': round(statistics.mean(errs), 2),
        'rmse': round((statistics.mean([e * e for e in errs])) ** 0.5, 2),
        'exact_pct': round(100 * sum(1 for e in errs if e == 0) / len(errs), 1),
        'within1_pct': round(100 * sum(1 for e in errs if e <= 1) / len(errs), 1),
        'within2_pct': round(100 * sum(1 for e in errs if e <= 2) / len(errs), 1),
        'rows': rows,
    }

def long_run(model, paths, minutes, conf, imgsz):
    import psutil
    proc = psutil.Process(os.getpid())
    start_rss = proc.memory_info().rss / 1048576
    per_min = []
    errors = 0
    t_end = time.time() + minutes * 60
    while time.time() < t_end:
        m_start = time.time()
        n = 0
        lat = []
        while time.time() - m_start < 60 and time.time() < t_end:
            p = paths[n % len(paths)]
            t = time.perf_counter()
            try:
                model.predict(p, conf=conf, imgsz=imgsz, verbose=False)
            except Exception:
                errors += 1
            lat.append(time.perf_counter() - t)
            n += 1
        if lat:
            per_min.append({'minute': len(per_min) + 1, 'frames': n, 'fps': round(n / (time.time() - m_start), 2), 'mean_ms': round(1000 * statistics.mean(lat), 2), 'rss_mb': round(proc.memory_info().rss / 1048576, 1)})
    fps_vals = [x['fps'] for x in per_min]
    return {
        'minutes': minutes,
        'errors': errors,
        'fps_min': min(fps_vals) if fps_vals else None,
        'fps_mean': round(statistics.mean(fps_vals), 2) if fps_vals else None,
        'fps_max': max(fps_vals) if fps_vals else None,
        'fps_cv_pct': round(100 * statistics.pstdev(fps_vals) / statistics.mean(fps_vals), 2) if len(fps_vals) > 1 else 0,
        'rss_start_mb': round(start_rss, 1),
        'rss_end_mb': round(proc.memory_info().rss / 1048576, 1),
        'per_minute': per_min,
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--images', default='tests/data/headcount')
    ap.add_argument('--labels', default='tests/data/headcount/labels.json')
    ap.add_argument('--faces', default='tests/data/faces')
    ap.add_argument('--model', default='models/yolov8n_scuthead.pt')
    ap.add_argument('--conf', type=float, default=0.25)
    ap.add_argument('--imgsz', type=int, default=1280)
    ap.add_argument('--fps-frames', type=int, default=60)
    ap.add_argument('--minutes', type=float, default=3)
    ap.add_argument('--outdir', default='tests/results')
    args = ap.parse_args()
    model = load_yolo(args.model)
    img_paths = [os.path.join(args.images, f) for f in sorted(os.listdir(args.images)) if f.lower().endswith(('.jpg', '.jpeg', '.png'))]
    if not img_paths:
        raise SystemExit('khong co anh trong ' + args.images)
    result = {
        'model': args.model,
        'conf': args.conf,
        'imgsz': args.imgsz,
        'yolo_fps': measure_fps(model, img_paths, args.fps_frames, args.conf, args.imgsz),
        'face_fps': measure_face_fps(args.faces, args.fps_frames) if os.path.isdir(args.faces) else None,
    }
    if os.path.exists(args.labels):
        labels = json.load(open(args.labels, encoding='utf-8'))
        result['headcount'] = headcount_accuracy(model, args.images, labels, args.conf, args.imgsz)
    if args.minutes > 0:
        result['long_run'] = long_run(model, img_paths, args.minutes, args.conf, args.imgsz)
    os.makedirs(args.outdir, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    base = os.path.join(args.outdir, 'perf_headcount_' + ts)
    json.dump(result, open(base + '.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    with open(base + '.md', 'w', encoding='utf-8') as f:
        f.write('# Do hieu nang, dem nguoi va do on dinh\n\n')
        f.write('- Model: %s, conf %.2f, imgsz %d\n\n' % (args.model, args.conf, args.imgsz))
        y = result['yolo_fps']
        f.write('## FPS YOLO dem nguoi\n- %d frame: trung binh %.2f ms, trung vi %.2f ms, p95 %.2f ms, %.2f FPS\n\n' % (y['frames'], y['mean_ms'], y['median_ms'], y['p95_ms'], y['fps']))
        ff = result.get('face_fps')
        if ff:
            f.write('## FPS pipeline khuon mat\n- Detect %.2f ms, embedding %.2f ms, ca pipeline %.2f ms, %.2f FPS\n\n' % (ff['detect_ms_mean'], ff['embed_ms_mean'] or 0, ff['pipeline_ms_mean'] or 0, ff['pipeline_fps'] or 0))
        hc = result.get('headcount')
        if hc:
            f.write('## Do chinh xac dem nguoi\n- %d anh: MAE %.2f, RMSE %.2f, dung tuyet doi %.1f%%, sai so <=1 %.1f%%, <=2 %.1f%%\n\n' % (hc['images'], hc['mae'], hc['rmse'], hc['exact_pct'], hc['within1_pct'], hc['within2_pct']))
            f.write('| Anh | Thuc | Do | Lech |\n|---|---|---|---|\n')
            for r in hc['rows']:
                f.write('| %s | %d | %d | %+d |\n' % (r['image'], r['true'], r['pred'], r['error']))
            f.write('\n')
        lr = result.get('long_run')
        if lr:
            f.write('## Do on dinh chay dai\n- %.0f phut, %d loi: FPS min %.2f, trung binh %.2f, max %.2f, bien do %.1f%%; RAM %.1f -> %.1f MB\n\n' % (lr['minutes'], lr['errors'], lr['fps_min'], lr['fps_mean'], lr['fps_max'], lr['fps_cv_pct'], lr['rss_start_mb'], lr['rss_end_mb']))
    print(json.dumps(result, ensure_ascii=False, indent=2)[:2500])
    print('saved', base)

if __name__ == '__main__':
    main()