import sys
import argparse
import xml.etree.ElementTree as ET
import re
import subprocess
import os
import json
import gzip
import zlib
from pathlib import Path

def parse_args():
    """Parse command line arguments with minimal code"""
    parser = argparse.ArgumentParser(description='Extract files from BMW SWFL binary files')
    parser.add_argument('-i', '--input', required=True, help='Input binary file')
    parser.add_argument('-x', '--xml', help='XML manifest file (auto-detected if not provided)')
    parser.add_argument('-o', '--output', help='Output directory (defaults to <input>_extracted)')
    
    args = parser.parse_args()
    
    # Auto-detect XML file if not provided
    if not args.xml:
        # Try multiple patterns for XML file detection
        input_dir = os.path.dirname(args.input) if os.path.dirname(args.input) else '.'
        input_basename = os.path.basename(args.input)
        
        # Pattern 1: Replace .bin with .xml
        possible_xml1 = os.path.join(input_dir, input_basename.replace('.bin', '.xml'))
        
        # Pattern 2: Add .xml extension
        base_name = os.path.splitext(input_basename)[0]
        possible_xml2 = os.path.join(input_dir, base_name + ".xml")
        
        # Pattern 3: Replace .bin. with .xml.
        possible_xml3 = os.path.join(input_dir, input_basename.replace('.bin.', '.xml.'))
        
        for possible_xml in [possible_xml1, possible_xml2, possible_xml3]:
            if os.path.exists(possible_xml):
                args.xml = possible_xml
                break
        else:
            parser.error("No XML file specified and could not auto-detect")
    
    # Set default output directory
    if not args.output:
        args.output = args.input + '_extracted'
    
    print(f'input: {args.input}')
    print(f'xml: {args.xml}')
    print(f'output: {args.output}')
    
    return args


def parse_xml(xmlfile):
    """Parse the XML file and extract FLASH-SEGMENTS information"""
    try:
        with open(xmlfile, "r", encoding='utf-8') as xml_file:
            xml_string = xml_file.read()
    except IOError:
        print(f'\nNo such file or directory: {xmlfile}')
        sys.exit(2)
 
    # Remove namespace declarations that might interfere with parsing
    xml_string = re.sub(' xmlns="[^"]+"', '', xml_string, count=1)
    xml_string = re.sub(' xmlns:xsi="[^"]+"', '', xml_string, count=1)
    xml_string = re.sub(' xsi:noNamespaceSchemaLocation="[^"]+"', '', xml_string, count=1)

    root = ET.fromstring(xml_string)
    flashsegments = []
  
    # Find all FLASH-SEGMENT elements
    for flashsegment in root.findall('.//FLASH-SEGMENT'):
        segment = {
            'short_name': '',
            'long_name': '',
            'source_start': 0,
            'source_end': 0,
            'target_start': 0,
            'target_end': 0,
            'compression_status': 'UNCOMPRESSED',
            'compression_method': 'none',
            'checksum': ''
        }

        # Get compression status
        if flashsegment.attrib.get('COMPRESSION-STATUS') == "COMPRESSED":
            segment['compression_status'] = "COMPRESSED"

        # Extract segment information using match-like pattern matching
        for elem_name, elem in [
            ('SHORT-NAME', flashsegment.find('SHORT-NAME')),
            ('LONG-NAME', flashsegment.find('LONG-NAME')),
            ('SOURCE-START-ADDRESS', flashsegment.find('SOURCE-START-ADDRESS')),
            ('SOURCE-END-ADDRESS', flashsegment.find('SOURCE-END-ADDRESS')),
            ('TARGET-START-ADDRESS', flashsegment.find('TARGET-START-ADDRESS')),
            ('TARGET-END-ADDRESS', flashsegment.find('TARGET-END-ADDRESS')),
            ('COMPRESSION-METHOD', flashsegment.find('COMPRESSION-METHOD')),
            ('CHECKSUM', flashsegment.find('CHECKSUM'))
        ]:
            if elem is not None:
                match elem_name:
                    case 'SHORT-NAME':
                        segment['short_name'] = elem.text
                    case 'LONG-NAME':
                        segment['long_name'] = elem.text
                    case 'SOURCE-START-ADDRESS':
                        segment['source_start'] = int(elem.text, 16)
                    case 'SOURCE-END-ADDRESS':
                        segment['source_end'] = int(elem.text, 16)
                    case 'TARGET-START-ADDRESS':
                        segment['target_start'] = int(elem.text, 16)
                    case 'TARGET-END-ADDRESS':
                        segment['target_end'] = int(elem.text, 16)
                    case 'COMPRESSION-METHOD':
                        segment['compression_method'] = elem.text
                    case 'CHECKSUM':
                        segment['checksum'] = elem.text

        flashsegments.append(segment)

    return flashsegments


def decompress_data(data, compression_method):
    """Decompress data using the specified compression method"""
    match compression_method.lower():
        case 'gz' | 'gzip':
            try:
                return gzip.decompress(data)
            except Exception as e:
                print(f"    Gzip decompression failed: {e}")
                try:
                    return zlib.decompress(data)
                except Exception as e2:
                    print(f"    Zlib decompression failed: {e2}")
                    return None
        case 'nrv' | 'ucl':
            try:
                result = subprocess.run([unucl_exec], input=data, capture_output=True, timeout=60)
                if result.returncode == 0:
                    return result.stdout
                else:
                    print(f"    Unucl decompression failed: {result.stderr.decode()}")
                    return None
            except Exception as e:
                print(f"    Unucl decompression error: {e}")
                return None
        case _:
            print(f"    Unknown compression method: {compression_method}")
            return None


def extract_bin(infile, segments, output_dir):
    """Read the bin file and extract segments"""
    try:
        in_file = open(infile, "rb")
    except IOError:
        print(f'\nNo such file or directory: {infile}')
        sys.exit(2)

    # Create output directory if it doesn't exist
    os.makedirs(output_dir, exist_ok=True)

    extracted_files = []

    for segment in segments:
        source_size = segment['source_end'] - segment['source_start'] + 1
        target_size = segment['target_end'] - segment['target_start'] + 1

        print(f"Processing segment: {segment['short_name']} ({segment['long_name']})")
        print(f"  Source: 0x{segment['source_start']:08X} - 0x{segment['source_end']:08X} (size: {source_size})")
        print(f"  Target: 0x{segment['target_start']:08X} - 0x{segment['target_end']:08X} (size: {target_size})")
        print(f"  Compression: {segment['compression_status']} ({segment['compression_method']})")

        # Seek to the correct position in the input file
        in_file.seek(segment['source_start'])
        
        # Read the segment data
        in_buff = in_file.read(source_size)
        
        if len(in_buff) != source_size:
            raise Exception(f"Expected {source_size} bytes but read {len(in_buff)} bytes")

        # Handle compression
        if segment['compression_status'] == "COMPRESSED":
            print("  Decompressing...")
            out_buff = decompress_data(in_buff, segment['compression_method'])
            if out_buff is None:
                print("  Decompression failed, using original compressed data")
                out_buff = in_buff
            else:
                print(f"  Decompressed: {len(out_buff)} bytes")
        else:
            out_buff = in_buff

        # Determine output filename
        output_filename = segment['long_name'] if segment['long_name'] else f"{segment['short_name']}.bin"
        output_filename = os.path.basename(output_filename)
        output_path = os.path.join(output_dir, output_filename)
        
        # Write the extracted file
        with open(output_path, 'wb') as out_file:
            out_file.write(out_buff)
        
        print(f"  Extracted to: {output_path}")
        extracted_files.append({
            'filename': output_filename,
            'path': output_path,
            'size': len(out_buff),
            'segment': segment
        })

    in_file.close()
    return extracted_files


def create_manifest(extracted_files, output_dir, input_file, xml_file):
    """Create a manifest file with information about extracted files"""
    manifest_path = os.path.join(output_dir, 'extraction_manifest.json')
    
    manifest = {
        'extraction_info': {
            'input_file': input_file,
            'xml_file': xml_file,
            'extraction_date': str(Path().cwd()),
            'total_files': len(extracted_files)
        },
        'extracted_files': []
    }
    
    for file_info in extracted_files:
        manifest['extracted_files'].append({
            'filename': file_info['filename'],
            'path': file_info['path'],
            'size': file_info['size'],
            'segment_info': file_info['segment']
        })
    
    with open(manifest_path, 'w') as f:
        json.dump(manifest, f, indent=2)
    
    print(f"Manifest created: {manifest_path}")


if __name__ == "__main__":
    args = parse_args()

    # Determine unucl executable path
    match sys.platform:
        case platform if platform.startswith('linux'):
            unucl_exec = "./unucl/unucl.linux.x86-64"
        case platform if platform.startswith('win32'):
            unucl_exec = "./unucl/unucl.exe"
        case _:
            print('unucl not compiled for this platform')
            sys.exit(2)

    # Check if unucl executable exists
    if not os.path.exists(unucl_exec):
        print(f'unucl executable not found at: {unucl_exec}')
        sys.exit(2)

    print(f"Using unucl: {unucl_exec}")

    # Parse XML and extract segments
    segments = parse_xml(args.xml)
    print(f"Found {len(segments)} flash segments")

    # Extract files from bin
    extracted_files = extract_bin(args.input, segments, args.output)

    # Create manifest
    create_manifest(extracted_files, args.output, args.input, args.xml)

    print(f"\nExtraction complete! {len(extracted_files)} files extracted to: {args.output}")
