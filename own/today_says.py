import sys; sys.dont_write_bytecode=True
from pathlib import Path
from mcp_json_yaml_toml.services.file_check import parse_file, check_data
from mcp_json_yaml_toml.formats.base import detect_file_format
d,_=parse_file(Path(sys.argv[1]),detect_file_format(sys.argv[1])); r=check_data(d,Path(sys.argv[2]),None,float('inf')); print(r.whole_result); print((r.valid_part or r.message).replace('; ','\n'))
