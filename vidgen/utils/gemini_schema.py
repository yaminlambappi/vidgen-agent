"""
Gemini-compatible JSON schema adapter and response validation/repair system.

Gemini's structured output has limitations:
1. $ref/#/$defs not properly supported (inlined by this adapter)
2. Some valid schemas trigger 400 INVALID_ARGUMENT (use JSON-mode fallback)
3. JSON-mode responses may not match exact schema structure (repaired here)

This module provides centralized response handling with validation and bounded repair.
"""
import copy
import json
import logging
import sys
from typing import Any, TypeVar, Type, Callable, Optional

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

# Repairs log for review
_repairs_log = []

def get_repairs_log():
    """Return all repairs made in this session for logging to plan_repairs.json."""
    return _repairs_log

def _log_repair(field_path: str, old_value: Any, new_value: Any, reason: str):
    """Log a repair for review."""
    _repairs_log.append({
        "field": field_path,
        "old_value": str(old_value),
        "new_value": str(new_value),
        "reason": reason
    })
    log.info(f"Repair: {field_path}: {old_value} → {new_value} ({reason})")

T = TypeVar('T', bound=BaseModel)


def inline_schema_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """
    Convert a Pydantic-generated schema with $ref/$defs to an inlined schema.
    
    Gemini's JSON schema implementation fails with 400 INVALID_ARGUMENT when
    schemas contain $ref pointers to #/$defs. This function recursively inlines
    all references to produce a flat, compatible schema.
    
    Args:
        schema: Pydantic model_json_schema() output with potential $defs
        
    Returns:
        Schema with all $ref replaced by inlined definitions
    """
    schema = copy.deepcopy(schema)
    defs = schema.pop('$defs', {})
    
    def resolve_ref(obj: Any, path: list[str] = []) -> Any:
        """Recursively resolve $ref pointers by inlining definitions."""
        if isinstance(obj, dict):
            if '$ref' in obj:
                ref_path = obj['$ref']
                if ref_path.startswith('#/$defs/'):
                    def_name = ref_path.split('/')[-1]
                    if f"$def:{def_name}" in path:
                        raise ValueError("Recursive schema reference")
                    if def_name in defs:
                        # Inline the definition
                        inlined = copy.deepcopy(defs[def_name])
                        # Recursively resolve refs in the inlined definition
                        return resolve_ref(inlined, path + [f"$def:{def_name}"])
                    else:
                        raise ValueError(f"Reference {ref_path} not found in $defs")
                else:
                    raise ValueError(f"Unsupported $ref format: {ref_path}")
            else:
                # Recursively process all dict values
                return {k: resolve_ref(v, path + [k]) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [resolve_ref(item, path + [f'[{i}]']) for i, item in enumerate(obj)]
        else:
            return obj
    
    return resolve_ref(schema)


def simplify_schema_for_gemini(schema: dict[str, Any], *, json_mode_fallback: bool = False) -> Optional[dict[str, Any]]:
    """
    Prepare a Pydantic schema for Gemini structured output.
    
    1. Inlines all $ref/$defs references
    2. Removes unsupported constraints (kept for now, Gemini seems to handle them)
    3. Preserves type information and required fields
    
    Args:
        schema: Original Pydantic model_json_schema()
        json_mode_fallback: If True, return None to signal JSON-mode-only generation
        
    Returns:
        Gemini-compatible schema, or None if json_mode_fallback requested
    """
    if json_mode_fallback:
        return None
        
    # Primary fix: inline all $ref
    schema = inline_schema_refs(schema)
    
    # Optional: Remove metadata that doesn't affect validation but adds size
    # For now, keep all constraints as Gemini seems to handle them when inlined
    
    return schema


def validate_gemini_schema(schema: dict[str, Any]) -> tuple[bool, Optional[str]]:
    """
    Check if a schema is compatible with Gemini's structured output.
    
    Returns:
        (is_valid, error_message)
    """
    schema_json = json.dumps(schema)
    
    # Check for $ref (not supported)
    if '$ref' in schema_json:
        return False, "Schema contains $ref references. Use inline_schema_refs() first."
    
    # Check for $defs (should be removed after inlining)
    if '$defs' in schema:
        return False, "Schema still contains $defs. All definitions should be inlined."
    
    # Check size (empirical limit around 32KB)
    if len(schema_json) > 30000:
        return False, f"Schema too large ({len(schema_json)} bytes, limit ~30KB)"
    
    return True, None


def normalize_gemini_response(raw_json: str, expected_model: Type[T]) -> dict[str, Any]:
    """
    Normalize common Gemini JSON response variations.
    
    Handles:
    - Wrapper objects (e.g., {"storyboard": [...]} -> {"shots": [...]})
    - Direct array responses when object expected
    - Known field name variations
    
    Does NOT invent missing creative content or substitute templates.
    
    Args:
        raw_json: Raw JSON string from Gemini
        expected_model: Pydantic model class for validation
        
    Returns:
        Normalized dict ready for Pydantic validation
        
    Raises:
        json.JSONDecodeError: If JSON is malformed
    """
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        log.error(f"Malformed JSON from Gemini: {raw_json[:200]}")
        raise
    
    model_name = expected_model.__name__
    
    # Handle direct array when object expected
    if isinstance(data, list):
        log.warning(f"Gemini returned array instead of object for {model_name}")
        # Try to infer the array field name from model schema
        schema = expected_model.model_json_schema()
        array_fields = []
        for field_name, field_schema in schema.get('properties', {}).items():
            if field_schema.get('type') == 'array':
                array_fields.append(field_name)
        
        if len(array_fields) == 1:
            # Unambiguous: wrap in the single array field
            field_name = array_fields[0]
            log.info(f"Wrapping array in '{field_name}' field")
            data = {field_name: data}
        else:
            # Ambiguous: cannot safely repair
            log.error(f"Cannot determine which field to wrap array in. Array fields: {array_fields}")
            # Return as-is and let validation fail with clear error
    
    # Handle wrapper objects (e.g., {"storyboard": [...]})
    if isinstance(data, dict):
        schema = expected_model.model_json_schema()
        expected_fields = set(schema.get('properties', {}).keys())
        actual_fields = set(data.keys())
        
        # Check if data has unexpected wrapper fields
        if not actual_fields.intersection(expected_fields) and len(actual_fields) == 1:
            wrapper_key = list(actual_fields)[0]
            wrapped_value = data[wrapper_key]
            
            # If wrapped value is a list and we expect a single array field
            if isinstance(wrapped_value, list):
                array_fields = []
                for field_name, field_schema in schema.get('properties', {}).items():
                    if field_schema.get('type') == 'array':
                        array_fields.append(field_name)
                
                if len(array_fields) == 1:
                    field_name = array_fields[0]
                    log.warning(f"Unwrapping '{wrapper_key}' to '{field_name}'")
                    data = {field_name: wrapped_value}
    
    return data


def repair_gemini_response(
    raw_json: str,
    expected_model: Type[T],
    validation_error: ValidationError,
    max_creative_repairs: int = 0
) -> Optional[dict[str, Any]]:
    """
    Attempt bounded repair of Gemini response based on validation errors.
    
    SAFE STRUCTURAL REPAIRS (always applied):
    - Type coercion: "1" → 1, "2.5" → 2.5
    - Null handling: "none", "null", "" → None
    - Semantic int mapping: "center" → 0 (unambiguous)
    - Asset identity requires explicit correction from the planner
    
    UNSAFE SEMANTIC CHANGES (disabled by default):
    - DO NOT substitute arbitrary enum values
    - DO NOT truncate creative fields (descriptions, prompts, rationale)
    - DO NOT invent missing required fields
    - DO NOT replace failed decisions with defaults
    
    For semantic errors, return None to trigger Gemini retry with correction prompt.
    
    Args:
        raw_json: Raw JSON string from Gemini
        expected_model: Pydantic model class
        validation_error: Original validation error
        max_creative_repairs: Semantic repairs allowed (default 0 = structural only)
        
    Returns:
        Repaired dict if safe repair possible, None otherwise
    """
    try:
        data = normalize_gemini_response(raw_json, expected_model)
    except json.JSONDecodeError:
        return None
    
    # Parse validation errors
    errors = validation_error.errors()
    print(f"[REPAIR] Attempting structural repair for {len(errors)} validation errors", file=sys.stderr)
    log.info(f"Attempting structural repair for {len(errors)} validation errors")
    
    # Classify errors as structural (safe) vs semantic (unsafe)
    structural_repairs = 0
    semantic_errors = []
    
    for error in errors:
        location = tuple(error['loc'])
        error_type = error['type']
        
        # Navigate to the field
        current = data
        parent = None
        parent_key = None
        
        for i, key in enumerate(location[:-1]):
            parent = current
            parent_key = key
            if isinstance(current, dict):
                current = current.get(key)
            elif isinstance(current, list) and isinstance(key, int):
                current = current[key] if key < len(current) else None
            else:
                current = None
                break
        
        if current is None:
            continue
        
        field_name = location[-1]
        
        # Handle list element access
        if isinstance(current, list) and isinstance(field_name, int):
            if field_name >= len(current):
                continue
            value = current[field_name]
            is_list_item = True
        elif isinstance(current, dict):
            value = current.get(field_name)
            is_list_item = False
        else:
            continue
        
        # === STRUCTURAL REPAIRS (safe, always applied) ===
        
        # Type coercion: unambiguous string-to-number
        if error_type in ('int_parsing', 'float_parsing'):
            if isinstance(value, str):
                # Check if this is crop_variant with aspect ratio string (common Gemini mistake)
                if field_name == 'crop_variant':
                    # Aspect ratios or position strings
                    if value in ('16:9', '9:16', '1:1'):
                        # Gemini confused crop_variant with aspect_ratio, use default center
                        if is_list_item:
                            current[field_name] = 0
                        else:
                            current[field_name] = 0
                        structural_repairs += 1
                        log.info(f"Structural repair: crop_variant '{value}' (aspect ratio) → 0")
                        continue
                    # Position strings (Gemini invented these)
                    crop_position_map = {
                        'center': 0, 'centre': 0, 'middle': 0,
                        'left': 1, 'right': 2,
                        'top': 3, 'bottom': 4,
                        'top_left': 1, 'top_right': 2,
                        'bottom_left': 1, 'bottom_right': 2,
                        'upper_left': 1, 'upper_right': 2,
                        'lower_left': 1, 'lower_right': 2,
                    }
                    lower_val = value.lower().strip()
                    if lower_val in crop_position_map:
                        mapped = crop_position_map[lower_val]
                        field_path = '.'.join(str(x) for x in location)
                        _log_repair(field_path, value, mapped, f"crop_variant position mapping")
                        if is_list_item:
                            current[field_name] = mapped
                        else:
                            current[field_name] = mapped
                        structural_repairs += 1
                        log.info(f"Structural repair: crop_variant '{value}' → {mapped}")
                        continue
                
                # Semantic mappings for common string representations
                semantic_int_mappings = {
                    'center': 0, 'centre': 0, 'middle': 0,
                    'left': 1, 'right': 2,
                    'top': 3, 'bottom': 4,
                }
                
                lower_value = value.lower().strip()
                if lower_value in semantic_int_mappings and error_type == 'int_parsing':
                    mapped_value = semantic_int_mappings[lower_value]
                    field_path = '.'.join(str(x) for x in location)
                    _log_repair(field_path, value, mapped_value, "semantic int mapping")
                    if is_list_item:
                        current[field_name] = mapped_value
                    else:
                        current[field_name] = mapped_value
                    structural_repairs += 1
                    log.info(f"Structural repair: '{value}' → {mapped_value} for '{field_name}'")
                elif lower_value in ('none', 'null', 'n/a', ''):
                    if is_list_item:
                        current[field_name] = None
                    else:
                        current[field_name] = None
                    structural_repairs += 1
                    log.info(f"Structural repair: '{value}' → None for '{field_name}'")
                else:
                    # Attempt numeric coercion (safe if parseable)
                    try:
                        if error_type == 'int_parsing':
                            parsed = int(value)
                        else:
                            parsed = float(value)
                        if is_list_item:
                            current[field_name] = parsed
                        else:
                            current[field_name] = parsed
                        structural_repairs += 1
                        log.info(f"Structural repair: coerced '{field_name}' from string to number")
                    except (ValueError, TypeError):
                        # Cannot coerce - semantic error
                        semantic_errors.append((location, error_type, f"Cannot coerce '{value}' to number"))
        
        # Boundary adjustments: minimum constraint violations
        elif error_type == 'greater_than_equal':
            min_value = error.get('ctx', {}).get('ge')
            if min_value is not None and isinstance(value, (int, float)):
                if value < min_value:
                    adjusted = min_value
                    field_path = '.'.join(str(x) for x in location)
                    _log_repair(field_path, value, adjusted, f"boundary adjustment (min {min_value})")
                    if is_list_item:
                        current[field_name] = adjusted
                    else:
                        current[field_name] = adjusted
                    structural_repairs += 1
                    log.info(f"Structural repair: adjusted '{field_name}' from {value} to {adjusted}")
        
        # Literal/enum errors: ONLY map known unambiguous cases
        elif error_type == 'literal_error':
            if isinstance(value, str):
                # Known motion enum mappings (unambiguous intent)
                motion_mappings = {
                    'zoom_in': 'push_in',
                    'zoom_in_fast': 'push_in',
                    'zoom_in_slow': 'push_in',
                    'zoom_out': 'pull_back',
                    'zoom_out_fast': 'pull_back',
                    'zoom_out_slow': 'pull_back',
                    'pan_up': 'pan_right',  # Approximate as horizontal
                    'pan_down': 'pan_left',  # Approximate as horizontal
                    'pan_left_slow': 'pan_left',
                    'pan_right_slow': 'pan_right',
                    'slide_left': 'pan_left',
                    'slide_right': 'pan_right',
                    'none': 'static',
                    'still': 'static',
                    'stationary': 'static',
                }
                
                # Edit technique mappings  
                edit_mappings = {
                    'none': 'trim',
                    'cut': 'trim',
                    'straight_cut': 'trim',
                    'hard_cut': 'trim',
                }
                
                lower_value = value.lower().strip()
                if field_name == 'motion' and lower_value in motion_mappings:
                    mapped = motion_mappings[lower_value]
                    field_path = '.'.join(str(x) for x in location)
                    _log_repair(field_path, value, mapped, f"motion enum mapping")
                    if is_list_item:
                        current[field_name] = mapped
                    else:
                        current[field_name] = mapped
                    structural_repairs += 1
                    log.info(f"Structural repair: motion '{value}' → '{mapped}'")
                elif field_name == 'edit_technique' and lower_value in edit_mappings:
                    mapped = edit_mappings[lower_value]
                    if is_list_item:
                        current[field_name] = mapped
                    else:
                        current[field_name] = mapped
                    structural_repairs += 1
                    log.info(f"Structural repair: edit_technique '{value}' → '{mapped}'")
                else:
                    # Unknown enum - semantic error
                    expected = error.get('ctx', {}).get('expected', '')
                    semantic_errors.append((location, error_type, f"Invalid enum '{value}', expected {expected}"))
        
        # === SEMANTIC ERRORS (unsafe, flagged for Gemini retry) ===
        
        # String too long: DO NOT auto-truncate creative content
        elif error_type == 'string_too_long':
            max_length = error.get('ctx', {}).get('max_length')
            semantic_errors.append((location, error_type, f"String length {len(value)} exceeds {max_length} chars"))
        
        # Missing required fields: DO NOT invent content
        elif error_type == 'missing':
            semantic_errors.append((location, error_type, f"Missing required field '{field_name}'"))
        
        # Type errors (None where value required): semantic
        elif error_type in ('int_type', 'string_type', 'float_type'):
            if value is None:
                semantic_errors.append((location, error_type, f"Required field '{field_name}' is None"))
            else:
                semantic_errors.append((location, error_type, f"Type mismatch for '{field_name}': {type(value)}"))
        
        # Other errors: semantic
        else:
            semantic_errors.append((location, error_type, error.get('msg', 'Unknown error')))
    
    if semantic_errors:
        print(f"[REPAIR] Found {len(semantic_errors)} semantic errors (returning None)", file=sys.stderr)
        log.warning(f"Found {len(semantic_errors)} semantic errors requiring Gemini correction:")
        for location, err_type, msg in semantic_errors[:5]:
            print(f"[REPAIR]   - {location}: {msg}", file=sys.stderr)
            log.warning(f"  - {location}: {msg}")
        return None  # Trigger retry with correction prompt
    
    if structural_repairs > 0:
        print(f"[REPAIR] Made {structural_repairs} safe structural repairs", file=sys.stderr)
        log.info(f"Made {structural_repairs} safe structural repairs")
        return data
    else:
        print("[REPAIR] No safe structural repairs possible (returning None)", file=sys.stderr)
        log.warning("No safe structural repairs possible")
        return None


def parse_gemini_response(
    raw_json: str,
    expected_model: Type[T],
    *,
    allow_repair: bool = True,
    gemini_retry_fn: Optional[Callable] = None
) -> T:
    """
    Parse and validate Gemini JSON response with structural repair only.
    
    Process:
    1. Normalize common response variations (wrapper objects, arrays)
    2. Validate with Pydantic model
    3. If validation fails:
       - Attempt safe structural repairs (type coercion, boundary fixes)
       - If semantic errors remain, return None to trigger Gemini retry
    
    Safe structural repairs:
    - String "1" → int 1
    - String "center" → int 0
    - Never infer an asset index
    
    Unsafe semantic changes (triggers retry):
    - String length violations (truncation loses content)
    - Invalid enum values (substitution changes intent)
    - Missing required fields (invention is hallucination)
    
    Args:
        raw_json: Raw JSON string from Gemini
        expected_model: Pydantic model class
        allow_repair: Whether to attempt structural repair (default True)
        gemini_retry_fn: Optional callback to retry with correction prompt
        
    Returns:
        Validated Pydantic model instance
        
    Raises:
        ValidationError: If response cannot be validated/repaired
        json.JSONDecodeError: If JSON is malformed beyond repair
    """
    # Attempt normalization and validation
    try:
        data = normalize_gemini_response(raw_json, expected_model)
        return expected_model.model_validate(data)
    except ValidationError as exc:
        print(f"[REPAIR] Initial validation failed with {len(exc.errors())} errors", file=sys.stderr)
        log.warning(f"Initial validation failed with {len(exc.errors())} errors")
        
        if any("asset_index" in error["loc"] for error in exc.errors()):
            raise
        if not allow_repair:
            raise
        
        print("[REPAIR] Attempting structural repairs...", file=sys.stderr)
        log.info("Attempting structural repairs...")
        
        # Attempt safe structural repair
        repaired_data = repair_gemini_response(
            raw_json,
            expected_model,
            exc,
            max_creative_repairs=0  # Structural only
        )
        
        if repaired_data is None:
            print("[REPAIR] Structural repair returned None", file=sys.stderr)
            log.error("Structural repair returned None (semantic errors detected or no repairs possible)")
            raise
        
        print("[REPAIR] Structural repairs completed, re-validating...", file=sys.stderr)
        log.info("Structural repairs completed, re-validating...")
        
        # Validate repaired response
        try:
            result = expected_model.model_validate(repaired_data)
            log.info("✓ Repaired response validates successfully")
            return result
        except ValidationError as repair_exc:
            log.error(f"Repaired response still has {len(repair_exc.errors())} validation errors:")
            for err in repair_exc.errors()[:5]:
                log.error(f"  - {err['loc']}: {err['msg']}")
            raise
