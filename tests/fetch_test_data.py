"""Tải dữ liệu ảnh cho hai bài đo nhận diện và đếm người.

Dữ liệu không nằm trong kho vì dung lượng và điều kiện sử dụng. Script tải:

- Ảnh khuôn mặt của 5 người từ bộ 5-celebrity-faces-dataset (repo Udacity).
- 15 ảnh COCO val2017. Nhãn số người nằm trong tests/headcount_labels.json.

Cách dùng:

    python tests/fetch_test_data.py

Sau khi tải xong, chạy:

    python tests/face_accuracy_test.py --data tests/data/faces
    python tests/perf_headcount_test.py --images tests/data/headcount --labels tests/data/headcount/labels.json --faces tests/data/faces --minutes 3
"""

import json
import os
import ssl
import urllib.parse
import urllib.request


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FACE_REPO = "udacity/CN-Face-Recognition"
FACE_API = "https://api.github.com/repos/%s/git/trees/master?recursive=1" % FACE_REPO
COCO_URL = "http://images.cocodataset.org/val2017/%s"


def fetch_bytes(url):
    req = urllib.request.Request(url, headers={"User-Agent": "smartclassroom-test"})
    context = ssl._create_unverified_context()
    return urllib.request.urlopen(req, timeout=60, context=context).read()


def fetch_faces(dest):
    tree = json.loads(fetch_bytes(FACE_API).decode("utf-8"))
    paths = [
        item["path"]
        for item in tree["tree"]
        if item["type"] == "blob"
        and item["path"].startswith("5-celebrity-faces-dataset/")
        and item["path"].lower().endswith((".jpg", ".jpeg", ".png"))
    ]
    count = 0
    for path in paths:
        parts = path.split("/")
        if len(parts) != 4:
            continue
        split, person, filename = parts[1], parts[2], parts[3]
        out_dir = os.path.join(dest, person)
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, ("val_" if split == "data" else "") + filename[-60:])
        if os.path.exists(out):
            continue
        url = "https://raw.githubusercontent.com/%s/master/%s" % (
            FACE_REPO,
            urllib.parse.quote(path),
        )
        try:
            with open(out, "wb") as handle:
                handle.write(fetch_bytes(url))
            count += 1
        except Exception as exc:
            print("skip", path, str(exc)[:80])
    print("face images:", count)


def fetch_coco(dest):
    labels_path = os.path.join(ROOT, "tests", "headcount_labels.json")
    if not os.path.exists(labels_path):
        print("Thiếu", labels_path)
        return
    labels = json.load(open(labels_path, encoding="utf-8"))
    count = 0
    for name in labels:
        image_id = name.replace("coco_", "").replace(".jpg", "")
        out = os.path.join(dest, name)
        if os.path.exists(out):
            continue
        try:
            with open(out, "wb") as handle:
                handle.write(fetch_bytes(COCO_URL % (image_id + ".jpg")))
            count += 1
        except Exception as exc:
            print("skip", name, str(exc)[:80])
    print("coco images:", count)


def main():
    faces = os.path.join(ROOT, "tests", "data", "faces")
    headcount = os.path.join(ROOT, "tests", "data", "headcount")
    os.makedirs(faces, exist_ok=True)
    os.makedirs(headcount, exist_ok=True)
    fetch_faces(faces)
    fetch_coco(headcount)


if __name__ == "__main__":
    main()
