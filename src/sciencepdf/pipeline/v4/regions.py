"""Strict image-pixel region contract shared by review and knowledge."""
import math

def bbox_ok(bbox,width,height):
    return (type(width) is int and type(height) is int and width>0 and height>0
            and type(bbox) is list and len(bbox)==4
            and all(type(v) is int for v in bbox)
            and 0<=bbox[0]<bbox[2]<=width and 0<=bbox[1]<bbox[3]<=height)

def enclosing_box(bbox,width,height):
    if (type(width) is not int or type(height) is not int or width<=0 or height<=0
        or type(bbox) is not list or len(bbox)!=4
        or any(type(v) not in (int,float) or not math.isfinite(v) for v in bbox)
        or not 0<=bbox[0]<bbox[2]<=width or not 0<=bbox[1]<bbox[3]<=height):
        raise ValueError('Region must be finite xyxy within image bounds')
    result=[math.floor(bbox[0]),math.floor(bbox[1]),math.ceil(bbox[2]),math.ceil(bbox[3])]
    if not bbox_ok(result,width,height):raise ValueError('Region cannot be represented by valid integer pixels')
    return result
