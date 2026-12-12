"""Repair reversible legacy UTF-8/Windows mojibake for display; rename remains available."""
def display_name(value):
    text=str(value or '')
    for encoding in ('gb18030','cp1252'):
        try:
            candidate=text.encode(encoding).decode('utf-8')
            if candidate!=text and all(ord(c)>=32 for c in candidate):return candidate
        except (UnicodeError,LookupError):pass
    return text
