#!/usr/bin/env python3
"""Create a simple 32x32 ICO file with a blue circle on white background."""

import struct
import zlib

def create_simple_ico():
    width, height = 32, 32
    
    # Create a simple 32x32 ARGB bitmap (blue circle on white)
    pixels = []
    for y in range(height):
        for x in range(width):
            # Center coordinates
            cx, cy = width // 2, height // 2
            # Distance from center
            dx, dy = x - cx, y - cy
            dist = (dx*dx + dy*dy) ** 0.5
            
            if dist < 12:  # Blue circle with radius 12
                # BGRA format for ICO
                pixels.extend([200, 100, 50, 255])  # Blue-ish
            else:
                pixels.extend([255, 255, 255, 255])  # White
    
    # AND mask (1 bit per pixel, all 0 = opaque)
    and_mask = bytes([0] * ((width + 31) // 32 * 4) * height)
    
    # BMP info header (BITMAPINFOHEADER)
    bmp_header = struct.pack('<IiiHHIIiiII',
        40,      # biSize
        width,   # biWidth
        height * 2,  # biHeight (doubled for ICO)
        1,       # biPlanes
        32,      # biBitCount
        0,       # biCompression
        0,       # biSizeImage
        0,       # biXPelsPerMeter
        0,       # biYPelsPerMeter
        0,       # biClrUsed
        0        # biClrImportant
    )
    
    image_data = bmp_header + bytes(pixels) + and_mask
    
    # ICO file header
    ico_header = struct.pack('<HHH', 0, 1, 1)  # Reserved, Type=ICO, Count=1
    
    # ICO directory entry
    ico_entry = struct.pack('<BBBBHHII',
        width if width < 256 else 0,   # Width
        height if height < 256 else 0, # Height
        0,    # Color count
        0,    # Reserved
        1,    # Color planes
        32,   # Bits per pixel
        len(image_data),  # Size of image data
        6 + 16  # Offset to image data (header + 1 entry)
    )
    
    return ico_header + ico_entry + image_data

# Write the ICO file
ico_data = create_simple_ico()
with open('/Users/sunxiaolong/projects/bci-desktop/src-tauri/icons/icon.ico', 'wb') as f:
    f.write(ico_data)

print(f"Created icon.ico ({len(ico_data)} bytes)")
