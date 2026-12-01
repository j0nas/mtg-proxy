"""lz-string's ``decompressFromEncodedURIComponent``, for edh.land's share links.

edh.land packs a deck into its link with the JavaScript lz-string library
(https://github.com/pieroxy/lz-string). The Python port on PyPI (``lzstring``) is a
source-only 2018 release, unmaintained since, so this is the library's decoder,
line for line: about fifty lines, kept honest by tests against strings the JavaScript
library made.

lz-string works on UTF-16 code units, so a character outside the Basic Multilingual
Plane comes out as two surrogates; the result joins them back up at the end.
"""

from __future__ import annotations

URI_SAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-$"
_VALUE = {ch: i for i, ch in enumerate(URI_SAFE)}


class LZStringError(ValueError):
    """The input isn't something compressToEncodedURIComponent made."""


def decompress_from_encoded_uri_component(text: str) -> str:
    # A "+" that went through form decoding comes back as a space.
    text = text.replace(" ", "+")
    if not text:
        raise LZStringError("empty input")
    try:
        values = [_VALUE[ch] for ch in text]
    except KeyError as e:
        raise LZStringError(f"{e.args[0]!r} isn't in lz-string's URI alphabet") from None
    return _decompress(values, 32)


def _decompress(values: list[int], reset: int) -> str:
    length = len(values)
    state = {"val": values[0], "position": reset, "index": 1}

    def read(bits_wanted: int) -> int:
        bits, power, maxpower = 0, 1, 1 << bits_wanted
        while power != maxpower:
            resb = state["val"] & state["position"]
            state["position"] >>= 1
            if state["position"] == 0:
                state["position"] = reset
                i = state["index"]
                state["val"] = values[i] if i < length else 0
                state["index"] = i + 1
            if resb > 0:
                bits |= power
            power <<= 1
        return bits

    dictionary: dict[int, str] = {}
    enlarge_in, dict_size, num_bits = 4, 4, 3

    first = read(2)
    if first == 2:
        return ""
    if first not in (0, 1):
        raise LZStringError("corrupt input")
    c = chr(read(8 if first == 0 else 16))
    dictionary[3] = c
    w = c
    result = [c]
    while True:
        if state["index"] > length:
            raise LZStringError("input ends early")
        code = read(num_bits)
        if code in (0, 1):
            dictionary[dict_size] = chr(read(8 if code == 0 else 16))
            code = dict_size
            dict_size += 1
            enlarge_in -= 1
        elif code == 2:
            return _join_surrogates("".join(result))
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            entry = w + w[0]
        else:
            raise LZStringError("corrupt input")
        result.append(entry)
        dictionary[dict_size] = w + entry[0]
        dict_size += 1
        enlarge_in -= 1
        w = entry
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1


def _join_surrogates(s: str) -> str:
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
