"""Do ty le loi nhan dien va do chinh xac theo nguong cosine.

Chay:
    python tests/face_accuracy_test.py --data tests/data/faces

Du lieu: moi nguoi mot thu muc con. Script giu lai mot nguoi lam nguoi la
(khong dua vao gallery) de do FAR; nguoi con lai tach gallery/probe theo
chi so chan/le. Anh co tien to val_ luon la probe.
"""
import argparse, csv, glob, json, os, statistics, sys, time
from datetime import datetime

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
sys.path.insert(0, os.path.join(root, 'src'))
import cv2, numpy as np
from face_engine import FaceEngine

IMG_EXT = ('.jpg', '.jpeg', '.png', '.bmp')

def load_identities(root):
    ids = {}
    for person in sorted(os.listdir(root)):
        pdir = os.path.join(root, person)
        if os.path.isdir(pdir):
            files = sorted(f for f in os.listdir(pdir) if f.lower().endswith(IMG_EXT))
            if files:
                ids[person] = [os.path.join(pdir, f) for f in files]
    return ids

def embed(fe, path):
    img = cv2.imread(path)
    if img is None:
        return None
    faces = fe.process_frame(img)
    if not faces:
        return None
    face = fe.select_primary_face(faces)
    vec = fe.extract_embedding(img, face.get('landmarks'))
    if vec is None:
        return None
    v = np.asarray(vec, dtype=np.float32).ravel()
    n = np.linalg.norm(v)
    return v / n if n > 0 else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', default='tests/data/faces')
    ap.add_argument('--threshold-from', type=float, default=0.30)
    ap.add_argument('--threshold-to', type=float, default=0.90)
    ap.add_argument('--step', type=float, default=0.02)
    ap.add_argument('--outdir', default='tests/results')
    args = ap.parse_args()

    ids = load_identities(args.data)
    if len(ids) < 3:
        raise SystemExit('Can it nhat 3 nguoi de do ca FAR va FRR')
    people = sorted(ids)
    unknown = people[-1]
    known = people[:-1]
    gallery, probes = {}, []
    for person in known:
        files = ids[person]
        vals = [f for f in files if os.path.basename(f).startswith('val_')]
        rest = [f for f in files if f not in vals]
        g = rest[0::2][:10]
        gallery[person] = g
        probes += [(person, f, False) for f in rest[1::2] + vals]
    probes += [(unknown, f, True) for f in ids[unknown]]

    fe = FaceEngine(threshold=0.55)
    gal, fail = {}, 0
    t0 = time.time()
    for person, files in gallery.items():
        embs = []
        for f in files:
            e = embed(fe, f)
            if e is not None:
                embs.append(e)
        gal[person] = np.stack(embs) if embs else None
    gal = {k: v for k, v in gal.items() if v is not None}
    known = [p for p in known if p in gal]

    recs, lat = [], []
    for true_id, path, is_imp in probes:
        if not is_imp and true_id not in gal:
            continue
        t = time.perf_counter()
        e = embed(fe, path)
        lat.append(time.perf_counter() - t)
        if e is None:
            continue
        scored = sorted(((float(np.max(gal[p] @ e)), p) for p in known), reverse=True)
        best_score, best_id = scored[0]
        genuine = None
        if not is_imp:
            for s, p in scored:
                if p == true_id:
                    genuine = s; break
        recs.append({'path': path, 'true': true_id, 'pred': best_id, 'score': best_score, 'genuine': genuine, 'impostor': is_imp})

    genuine_n = sum(1 for r in recs if not r['impostor'])
    imp_n = sum(1 for r in recs if r['impostor'])
    rank1 = sum(1 for r in recs if not r['impostor'] and r['pred'] == r['true'])
    rows = []
    t = args.threshold_from
    best = None
    while t <= args.threshold_to + 1e-9:
        tp = sum(1 for r in recs if not r['impostor'] and r['pred'] == r['true'] and r['score'] >= t)
        fp_imp = sum(1 for r in recs if r['impostor'] and r['score'] >= t)
        fp_wrong = sum(1 for r in recs if not r['impostor'] and r['pred'] != r['true'] and r['score'] >= t)
        fn = sum(1 for r in recs if not r['impostor'] and not (r['pred'] == r['true'] and r['score'] >= t))
        fp = fp_imp + fp_wrong
        far = fp / (imp_n + 0) if imp_n else 0.0
        frr = fn / genuine_n if genuine_n else 0.0
        acc = (tp + (imp_n - fp_imp)) / len(recs) if recs else 0.0
        row = {'threshold': round(t, 2), 'TP': tp, 'FP': fp, 'FN': fn, 'FRR': round(frr, 4), 'FAR': round(far, 4), 'accuracy': round(acc, 4)}
        rows.append(row)
        if best is None or abs(frr - far) < abs(best['FRR'] - best['FAR']):
            best = row
        t += args.step

    os.makedirs(args.outdir, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    base = os.path.join(args.outdir, 'face_accuracy_' + ts)
    result = {
        'data': args.data,
        'gallery_identities': known,
        'unknown_identity': unknown,
        'gallery_images': sum(len(v) for v in gal.values()),
        'genuine_probes': genuine_n,
        'impostor_probes': imp_n,
        'rank1_correct': rank1,
        'rank1_accuracy': round(rank1 / genuine_n, 4) if genuine_n else 0,
        'embed_latency_ms_mean': round(1000 * statistics.mean(lat), 2) if lat else None,
        'embed_latency_ms_median': round(1000 * statistics.median(lat), 2) if lat else None,
        'elapsed_s': round(time.time() - t0, 2),
        'suggested_threshold': best,
        'sweep': rows,
    }
    json.dump(result, open(base + '.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    with open(base + '.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['threshold', 'TP', 'FP', 'FN', 'FRR', 'FAR', 'accuracy'])
        w.writeheader(); w.writerows(rows)
    with open(base + '.md', 'w', encoding='utf-8') as f:
        f.write('# Do chinh xac nhan dien khuon mat\n\n')
        f.write('- Du lieu: %s\n- Gallery: %s\n- Nguoi la: %s\n- Anh gallery: %d, probe that: %d, probe nguoi la: %d\n' % (args.data, ', '.join(known), unknown, result['gallery_images'], genuine_n, imp_n))
        f.write('- Rank-1 dung: %d/%d (%.2f%%)\n- Trich embedding: trung binh %.2f ms\n\n' % (rank1, genuine_n, 100 * result['rank1_accuracy'], result['embed_latency_ms_mean'] or 0))
        f.write('| Nguong | TP | FP | FN | FRR | FAR | Accuracy |\n|---|---|---|---|---|---|---|\n')
        for r in rows:
            f.write('| %.2f | %d | %d | %d | %.3f | %.3f | %.3f |\n' % (r['threshold'], r['TP'], r['FP'], r['FN'], r['FRR'], r['FAR'], r['accuracy']))
        f.write('\nNguong can bang FAR/FRR: %.2f (FRR=%.3f, FAR=%.3f, accuracy=%.3f)\n' % (best['threshold'], best['FRR'], best['FAR'], best['accuracy']))
    print(json.dumps(result, ensure_ascii=False, indent=2)[:1800])
    print('saved', base)

if __name__ == '__main__':
    main()