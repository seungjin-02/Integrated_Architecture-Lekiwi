"""Map labels, routes, exports and recoverable removal."""
import io
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import zipfile


def valid_name(name):
    return isinstance(name,str) and name.endswith('.yaml') and len(name.encode('utf8'))<=255 and len(name)>5 and not name.startswith('.') and '..' not in name and '/' not in name and '\\' not in name and name.isprintable()

class MapLibrary:
    def __init__(self, maps, metadata):
        self.maps=Path(maps).resolve();self.metadata=Path(metadata);self.lock=threading.RLock()
    def resolve(self,name):
        if not valid_name(name):raise ValueError('Invalid map name')
        p=(self.maps/name).resolve()
        if p.parent!=self.maps or not p.is_file():raise ValueError('Map not found')
        return p
    def read(self):
        with self.lock:
            if not self.metadata.exists():return {'version':1,'maps':{}}
            return json.loads(self.metadata.read_text(encoding='utf-8'))
    def save(self,name,label,route):
        if not isinstance(label,str) or len(label)>100:raise ValueError('Invalid label')
        if not isinstance(route,list) or len(route)>100:raise ValueError('Invalid route')
        points=[]
        for p in route:
            if not isinstance(p,dict) or any(type(p.get(k)) not in (int,float) or not math.isfinite(p[k]) or abs(p[k])>10000 for k in ('x','y','yaw')):raise ValueError('Invalid waypoint')
            points.append({k:p[k] for k in ('x','y','yaw')})
        with self.lock:
            self.resolve(name)
            data = self.read()
            data['maps'][name] = {'label': label, 'route': points}
            self._write(self.metadata, json.dumps(data, ensure_ascii=False, allow_nan=False))
            return data['maps'][name]

    @staticmethod
    def _write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.library-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def rename(self, name, label):
        if not isinstance(label, str) or len(label) > 100 or (label.strip() and not label.isprintable()):
            raise ValueError('Invalid label')
        with self.lock:
            self.resolve(name)
            data = self.read()
            entry = data['maps'].setdefault(name, {'route': []})
            entry['label'] = label.strip()
            self._write(self.metadata, json.dumps(data, ensure_ascii=False, allow_nan=False))
            return entry

    def trash(self, name):
        import yaml

        with self.lock:
            path = self.resolve(name)
            if path.name != name or (self.maps / name).is_symlink():
                raise ValueError('Map alias cannot be deleted')
            try:
                document = yaml.safe_load(path.read_text(encoding='utf-8'))
            except yaml.YAMLError as error:
                raise ValueError('Invalid map YAML') from error
            if not isinstance(document, dict) or not isinstance(document.get('image'), str):
                raise ValueError('Invalid map YAML')
            image = (path.parent / document['image']).resolve()
            remaining = [other for other in self.maps.glob('*.yaml')
                         if other != path and valid_name(other.name) and other.is_file()]
            shared = False
            for other in remaining:
                try:
                    other_map = yaml.safe_load(other.read_text(encoding='utf-8'))
                    if (other.parent / other_map['image']).resolve() == image:
                        shared = True
                except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError):
                    shared = True  # A damaged map may still refer to this image.
            candidates = [path]
            if (image.parent == self.maps and image.is_file() and not shared
                    and image.suffix.lower() in {'.pgm', '.png'} and image.stem == path.stem):
                candidates.append(image)
            state = path.with_suffix('.pbstream')
            if state.is_file() and not state.is_symlink():
                candidates.append(state)
            data = self.read()
            previous = data['maps'].pop(name, None)
            pointer = self.maps / 'last_map.txt'
            prior_pointer = pointer.read_text(encoding='utf-8') if pointer.is_file() else None
            trash_root = self.maps / '.trash'
            if trash_root.is_symlink():
                raise ValueError('Invalid trash directory')
            trash_root.mkdir(mode=0o700, exist_ok=True)
            destination = Path(tempfile.mkdtemp(dir=trash_root, prefix=path.stem[:24] + '-'))
            moved = []
            pointer_changed = False
            try:
                if previous is not None:
                    self._write(destination / 'mobile-route.json', json.dumps(previous, ensure_ascii=False))
                # Copy recovery metadata before making the map disappear from the list.
                for file in candidates:
                    os.replace(file, destination / file.name)
                    moved.append(file)
                if prior_pointer and prior_pointer.strip() == name:
                    latest = max(remaining, key=lambda file: file.stat().st_mtime, default=None)
                    self._write(pointer, f'{latest.name}\n' if latest else '')
                    pointer_changed = True
                if previous is not None:
                    self._write(self.metadata, json.dumps(data, ensure_ascii=False, allow_nan=False))
            except Exception:
                for file in reversed(moved):
                    os.replace(destination / file.name, file)
                if pointer_changed:
                    self._write(pointer, prior_pointer)
                (destination / 'mobile-route.json').unlink(missing_ok=True)
                destination.rmdir()
                raise
            return destination.name

    def export(self,name):
        import yaml
        p=self.resolve(name);document=yaml.safe_load(p.read_text(encoding='utf-8'))
        if not isinstance(document,dict) or not isinstance(document.get('image'),str):raise ValueError('Invalid map YAML')
        image=(p.parent/document['image']).resolve()
        if image.parent!=self.maps or not image.is_file() or image.suffix.lower() not in ('.pgm','.png'):raise ValueError('Invalid map image')
        files=[image];pb=p.with_suffix('.pbstream')
        if pb.exists():
            if pb.resolve().parent!=self.maps:raise ValueError('Invalid map state')
            files.append(pb)
        if sum(f.stat().st_size for f in files)>64*1024*1024:raise ValueError('Map export exceeds 64 MiB')
        document['image']=image.name
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(p.name,yaml.safe_dump(document,allow_unicode=True))
            for f in files:archive.write(f,f.name)
            meta=self.read()['maps'].get(name)
            if meta is not None:archive.writestr('mobile-route.json',json.dumps(meta,ensure_ascii=False,allow_nan=False))
        return buf.getvalue()
