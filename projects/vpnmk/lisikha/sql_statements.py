"""Split repository PostgreSQL migrations without splitting quoted SQL bodies.

No SQL interpretation/execution. Supports standard strings, E strings, quoted
identifiers, dollar quotes, line comments and nested block comments.
"""
import re


def statements(sql):
    if not isinstance(sql, str):
        raise TypeError('SQL text required')
    output, start, index, content = [], 0, 0, False
    state, tag, escaped, depth = 'normal', '', False, 0
    while index < len(sql):
        char = sql[index]
        pair = sql[index:index + 2]
        if state == 'line':
            if char in '\r\n': state = 'normal'
        elif state == 'block':
            if pair == '/*': depth += 1; index += 1
            elif pair == '*/':
                depth -= 1;index += 1
                if depth == 0: state = 'normal'
        elif state == 'dollar':
            if sql.startswith(tag, index):
                index += len(tag) - 1;state = 'normal'
        elif state in ('single', 'double'):
            quote = "'" if state == 'single' else '"'
            if escaped and char == '\\': index += 1
            elif char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote: index += 1
                else: state = 'normal'
        else:
            if pair == '--': state = 'line';index += 1
            elif pair == '/*': state = 'block';depth = 1;index += 1
            elif char in ("'", '"'):
                state = 'single' if char == "'" else 'double'
                escaped = char == "'" and index > 0 and sql[index - 1] in 'Ee' and (
                    index < 2 or not (sql[index - 2].isalnum() or sql[index - 2] in '_$'))
                content = True
            elif char == '$' and (index == 0 or not (sql[index - 1].isalnum() or sql[index - 1] in '_$')):
                match = re.match(r'\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$', sql[index:])
                if match:
                    tag = match.group();state = 'dollar';index += len(tag) - 1
                content = True
            elif char == ';':
                if content: output.append(sql[start:index].strip())
                start, content = index + 1, False
            elif not char.isspace(): content = True
        index += 1
    if state not in ('normal', 'line'):
        raise ValueError('Unterminated SQL quote or comment')
    if content: output.append(sql[start:].strip())
    return output
