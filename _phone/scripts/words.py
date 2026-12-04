import gzip
import io
import urllib.request
import zipfile

import msgpack

WHEEL = "https://files.pythonhosted.org/packages/24/61/62835c475d69872d30689f284497853fe33fe1d6dd18f57346d13305861d/wordfreq-3.1.1-py3-none-any.whl"
COUNT = 60000

wheel = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(WHEEL).read()))
buckets = msgpack.unpackb(gzip.decompress(wheel.read("wordfreq/data/large_en.msgpack.gz")), raw=False)[1:]
known = set(open("/usr/share/dict/british-english").read().split("\n"))
words, seen = [], set()
for bucket in buckets:
    for word in bucket:
        form = next((f for f in (word, word.capitalize(), word.upper()) if f in known), None)
        if form and len(form) > 1 and form.isascii() and form.replace("'", "").isalpha() and not form.endswith("'s") and form.lower() not in seen:
            seen.add(form.lower())
            words.append(form)
print("\n".join(words[:COUNT]))
