import json

def bounded_text(value,limit,allow_empty=False):
    if type(value) is not str or len(value)>limit or (not value and not allow_empty):
        raise ValueError("Invalid text")
    return value

def strict_json(raw):
    bounded_text(raw,8192)
    def pairs(items):
        result={}
        for k,v in items:
            if k in result: raise ValueError("Duplicate JSON key")
            result[k]=v
        return result
    def bad(_): raise ValueError("Invalid JSON constant")
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=bad)
