#!/usr/bin/env python3
"""修复JSON文件中被用作中文引号的ASCII双引号"""
import json

def fix_json(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    
    result = []
    i = 0
    depth = 0  # Track JSON structure: : increases, , } ] decrease
    
    while i < len(content):
        ch = content[i]
        
        if ch == '"':
            # Check context: is this a JSON delimiter or an inner quote?
            before = content[max(0,i-5):i]
            after = content[i+1:i+6]
            
            # Look backwards for JSON structural chars
            before_stripped = before.rstrip()
            
            # A " is a JSON delimiter if preceded by { [ , : or at line start
            # and followed by a value start or } ] ,
            is_delimiter = False
            
            if before_stripped == '' or before_stripped[-1] in '{[,:':
                is_delimiter = True
            elif after.strip() and after.strip()[0] in '}],:':
                is_delimiter = True
            
            if is_delimiter:
                result.append(ch)
            else:
                # This is a semantic quote inside Chinese text -> replace with '
                result.append("'")
        else:
            result.append(ch)
        
        i += 1
    
    fixed = ''.join(result)
    
    # Validate
    try:
        json.loads(fixed)
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(fixed)
        print("JSON fixed and validated successfully!")
        return True
    except json.JSONDecodeError as e:
        print(f"Fix failed, still invalid: {e}")
        # Save a copy for debugging
        with open(filepath + '.debug', 'w', encoding='utf-8') as f:
            f.write(fixed)
        return False

if __name__ == '__main__':
    fix_json('data/topics_today.json')
