"""Safe, bounded centered headlines for 1080x1920 ASS overlays.

WrapStyle 2 in the existing stylesheet disables automatic line wrapping.
Lay out explicit line breaks before rendering; never crop or truncate text.
"""
from functools import lru_cache
from math import ceil
import unicodedata

SAFE_WIDTH = 840
MAX_TITLE_LINES = 3

_ADVANCES = {' ': 0.3481, '!': 0.4561, '"': 0.5209, '#': 0.838, '$': 0.6958, '%': 1.002, '&': 0.872, "'": 0.3061, '(': 0.457, ')': 0.457, '*': 0.523, '+': 0.838, ',': 0.3798, '-': 0.415, '.': 0.3798, '/': 0.3653, '0': 0.6958, '1': 0.6958, '2': 0.6958, '3': 0.6958, '4': 0.6958, '5': 0.6958, '6': 0.6958, '7': 0.6958, '8': 0.6958, '9': 0.6958, ':': 0.3998, ';': 0.3998, '<': 0.838, '=': 0.838, '>': 0.838, '?': 0.5802, '@': 1.0, 'A': 0.7739, 'B': 0.7622, 'C': 0.7339, 'D': 0.8302, 'E': 0.6831, 'F': 0.6831, 'G': 0.8208, 'H': 0.8369, 'I': 0.372, 'J': 0.372, 'K': 0.7748, 'L': 0.6372, 'M': 0.9952, 'N': 0.8369, 'O': 0.8502, 'P': 0.733, 'Q': 0.8502, 'R': 0.77, 'S': 0.7202, 'T': 0.6822, 'U': 0.812, 'V': 0.7739, 'W': 1.103, 'X': 0.7709, 'Y': 0.7241, 'Z': 0.7252, '[': 0.457, '\\': 0.3653, ']': 0.457, '^': 0.838, '_': 0.5, '`': 0.5, 'a': 0.6748, 'b': 0.7158, 'c': 0.5928, 'd': 0.7158, 'e': 0.6783, 'f': 0.435, 'g': 0.7158, 'h': 0.7119, 'i': 0.3428, 'j': 0.3428, 'k': 0.665, 'l': 0.3428, 'm': 1.042, 'n': 0.7119, 'o': 0.687, 'p': 0.7158, 'q': 0.7158, 'r': 0.4931, 's': 0.5952, 't': 0.478, 'u': 0.7119, 'v': 0.6519, 'w': 0.9239, 'x': 0.645, 'y': 0.6519, 'z': 0.582, '{': 0.7119, '|': 0.3653, '}': 0.7119, '~': 0.838, '’': 0.3798, '‘': 0.3798, '“': 0.6572, '”': 0.6572, '–': 0.5, '—': 1.0, '•': 0.6392, '…': 1.0, '°': 0.5, 'é': 0.6783, 'É': 0.6831}

def _units(text):
    # Measured advances from the installed DejaVu Sans Bold font, plus a
    # conservative 15% margin. Unknown glyphs use a wide fallback.
    return sum(1.15*_ADVANCES.get(c,2.0 if unicodedata.east_asian_width(c) in ('W','F') else 1.4) for c in text)

@lru_cache(maxsize=128)
def fit(text, preferred=56, border=4, max_lines=MAX_TITLE_LINES):
    if not isinstance(text,str) or not text.strip() or len(text)>140 or any(c in text for c in '{}\\\n\r'):
        raise ValueError('Overlay must be bounded and free of ASS control characters')
    words=text.split()
    for line_limit,minimum in ((min(max_lines,2),min(preferred,40)),(max_lines,30)):
        for size in range(preferred,minimum-1,-1):
            lines=[]; line=''
            for word in words:
                if _units(word)*size+2*border>SAFE_WIDTH:
                    lines=[];break
                next_line=(line+' '+word).strip()
                if _units(next_line)*size+2*border>SAFE_WIDTH:
                    lines.append(line);line=word
                else:
                    line=next_line
            else:
                lines.append(line)
                if len(lines)<=line_limit and all(lines):
                    return size,tuple(lines)
    raise ValueError('Overlay cannot fit at readable size; shorten factual heading')

def event(text,end,*,start="0:00:00.00",y=210,preferred=56,border=4,max_lines=MAX_TITLE_LINES):
    size,lines=fit(text,preferred,border,max_lines)
    # Use conservative line height to keep subtitle and heading separate.
    bottom=y+ceil(1.40*size)*len(lines)+2*border
    if bottom>650:
        raise ValueError('Overlay would overlap the active picture/text safe area')
    escaped=r'\N'.join(lines)
    markup=r'{\an8\pos(540,'+str(y)+r')\fnDejaVu Sans\b1\fs'+str(size)+r'\bord'+str(border)+r'\q2}'+escaped
    return f'Dialogue: 1,{start},{end},Default,,0,0,0,,{markup}\n',bottom

def title_and_context(title,context,title_end,context_end=None,*,preferred=56,context_preferred=39):
    heading,bottom=event(title,title_end,y=210,preferred=preferred,border=4)
    sub,_=event(context,context_end or title_end,y=max(315,bottom+18),preferred=context_preferred,border=3,max_lines=2)
    return heading+sub
