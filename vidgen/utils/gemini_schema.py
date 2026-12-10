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
from typing import Any, TypeVar, Type

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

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
                    if def_name in defs:
                        # Inline the definition
                        inlined = copy.deepcopy(defs[def_name])
                        # Recursively resolve refs in the inlined definition
                        return resolve_ref(inlined, path + [def_name])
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


def simplify_schema_for_gemini(schema: dict[str, Any], *, json_mode_fallback: bool = False) -> dict[str, Any] | None:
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


def validate_gemini_schema(schema: dict[str, Any]) -> tuple[bool, str | None]:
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
    max_creative_repairs: int = 2
) -> dict[str, Any] | None:
    """
    Attempt bounded repair of Gemini response based on validation errors.
    
    Repair strategies:
    - Normalize wrapper objects and array responses
    - Provide default values for missing optional fields
    - Coerce types for simple mismatches (string to int, etc.)
    - Map invalid enum values to valid ones
    - Convert "none"/"null" strings to None
    - Adjust boundary violations (asset_index=0 -> 1)
    - Truncate overly long strings intelligently
    
    Does NOT:
    - Invent missing creative content
    - Substitute deterministic templates
    - Hallucinate required fields
    
    Args:
        raw_json: Raw JSON string from Gemini
        expected_model: Pydantic model class
        validation_error: Original validation error
        max_creative_repairs: Maximum repairs requiring creative decisions
        
    Returns:
        Repaired dict if successful, None if repair not possible
    """
    try:
        data = normalize_gemini_response(raw_json, expected_model)
    except json.JSONDecodeError:
        return None
    
    # Parse validation errors
    errors = validation_error.errors()
    log.info(f"Attempting repair for {len(errors)} validation errors")
    
    # Group errors by location for efficient repair
    error_map = {}
    for error in errors:
        location = tuple(error['loc'])
        if location not in error_map:
            error_map[location] = []
        error_map[location].append(error)
    
    repairs_made = 0
    creative_repairs = 0  # Only count repairs that make creative decisions
    
    for location, error_list in error_map.items():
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
        
        for error in error_list:
            error_type = error['type']
            
            # Handle missing fields (creative decision - counts toward limit)
            if error_type == 'missing':
                if creative_repairs >= max_creative_repairs or is_list_item:
                    continue
                schema = expected_model.model_json_schema()
                field_schema = schema.get('properties', {}).get(field_name, {})
                if 'default' in field_schema:
                    current[field_name] = field_schema['default']
                    repairs_made += 1
                    creative_repairs += 1
                    log.info(f"Repaired missing field '{field_name}' with default")
            
            # Handle string too long (mechanical truncation - no limit)
            elif error_type == 'string_too_long':
                if isinstance(value, str):
                    max_length = error.get('ctx', {}).get('max_length', 200)
                    # Truncate at word boundary with ellipsis indicator
                    if len(value) > max_length:
                        truncated = value[:max_length-3].rsplit(' ', 1)[0] + '...'
                        if is_list_item:
                            current[field_name] = truncated
                        else:
                            current[field_name] = truncated
                        repairs_made += 1
                        log.info(f"Truncated '{field_name}' from {len(value)} to {len(truncated)} chars")
            
            # Handle type parsing errors (mechanical - no limit)
            elif error_type in ('int_parsing', 'float_parsing'):
                if isinstance(value, str):
                    # Semantic mappings for common string representations
                    semantic_int_mappings = {
                        'center': 0, 'centre': 0, 'middle': 0,
                        'left': 1, 'right': 2,
                        'top': 3, 'bottom': 4,
                        'none': 0, 'null': 0, 'default': 0,
                    }
                    
                    lower_value = value.lower().strip()
                    if lower_value in semantic_int_mappings and error_type == 'int_parsing':
                        mapped_value = semantic_int_mappings[lower_value]
                        if is_list_item:
                            current[field_name] = mapped_value
                        else:
                            current[field_name] = mapped_value
                        repairs_made += 1
                        log.info(f"Mapped '{value}' -> {mapped_value} for '{field_name}'")
                    elif lower_value in ('none', 'null', 'n/a', ''):
                        if is_list_item:
                            current[field_name] = None
                        else:
                            current[field_name] = None
                        repairs_made += 1
                        log.info(f"Converted '{value}' to None for '{field_name}'")
                    else:
                        # Attempt numeric coercion
                        try:
                            if error_type == 'int_parsing':
                                parsed = int(value)
                            else:
                                parsed = float(value)
                            if is_list_item:
                                current[field_name] = parsed
                            else:
                                current[field_name] = parsed
                            repairs_made += 1
                            log.info(f"Coerced '{field_name}' from string to number")
                        except (ValueError, TypeError):
                            log.warning(f"Cannot coerce '{field_name}' value: {value}")
            
            # Handle greater_than_equal constraint violations (mechanical - no limit)
            elif error_type == 'greater_than_equal':
                min_value = error.get('ctx', {}).get('ge')
                if min_value is not None and isinstance(value, (int, float)):
                    # Adjust boundary violations (e.g., asset_index=0 should be 1)
                    if value < min_value:
                        adjusted = min_value
                        if is_list_item:
                            current[field_name] = adjusted
                        else:
                            current[field_name] = adjusted
                        repairs_made += 1
                        log.info(f"Adjusted '{field_name}' from {value} to {adjusted} (minimum: {min_value})")
            
            # Handle literal/enum errors (mechanical mapping - no limit)
            elif error_type == 'literal_error':
                if isinstance(value, str):
                    # Comprehensive enum value mappings
                    enum_mappings = {
                        # Motion mappings
                        'pan_zoom': 'push_in',
                        'zoom_in': 'push_in',
                        'zoom_out': 'pull_back',
                        'slide_left': 'pan_left',
                        'slide_right': 'pan_right',
                        'pan_up': 'pan_right',  # Approximate horizontal motion
                        'pan_down': 'pan_left',  # Approximate horizontal motion
                        'ken_burns_accent': 'static',
                        'punch_in': 'push_in',
                        'dolly_in': 'push_in',
                        'dolly_out': 'pull_back',
                        'track_left': 'pan_left',
                        'track_right': 'pan_right',
                        'none': 'static',
                        'still': 'static',
                        'stationary': 'static',
                        # Edit technique mappings
                        'cut': 'trim',
                        'dissolve': 'trim',
                        'fade': 'trim',
                        'static': 'trim',  # Edit technique, not motion
                        'crop': 'fallback_crop',
                        'match': 'match_cut',
                    }
                    
                    lower_value = value.lower().strip()
                    if lower_value in enum_mappings:
                        mapped = enum_mappings[lower_value]
                        if is_list_item:
                            current[field_name] = mapped
                        else:
                            current[field_name] = mapped
                        repairs_made += 1
                        log.info(f"Mapped enum '{value}' -> '{mapped}' for '{field_name}'")
                    else:
                        # Try to extract valid values from error context
                        expected_values = error.get('ctx', {}).get('expected', '')
                        if expected_values and isinstance(expected_values, str):
                            # Parse "X or Y or Z" format carefully
                            # Split by ' or ' and clean quotes
                            parts = expected_values.split(' or ')
                            valid_values = []
                            for part in parts:
                                cleaned = part.strip().strip("'\"")
                                if cleaned and not cleaned.startswith('...'):
                                    valid_values.append(cleaned)
                            
                            if valid_values:
                                # Use first valid value as fallback (creative decision)
                                if creative_repairs >= max_creative_repairs:
                                    continue
                                fallback = valid_values[0]
                                if is_list_item:
                                    current[field_name] = fallback
                                else:
                                    current[field_name] = fallback
                                repairs_made += 1
                                creative_repairs += 1
                                log.info(f"Used fallback enum '{fallback}' for '{field_name}' (was '{value}')")
    
    if repairs_made > 0:
        log.info(f"Made {repairs_made} repairs ({creative_repairs} creative)")
        return data
    else:
        log.warning("No repairs possible")
        return None


def parse_gemini_response(
    raw_json: str,
    expected_model: Type[T],
    *,
    allow_repair: bool = True,
    max_repair_attempts: int = 2
) -> T:
    """
    Parse and validate Gemini JSON response with optional repair.
    
    Process:
    1. Normalize common response variations
    2. Validate with Pydantic model
    3. If validation fails and repair allowed, attempt bounded repair
    4. Re-validate repaired response
    5. Fail explicitly if valid result cannot be obtained
    
    Args:
        raw_json: Raw JSON string from Gemini
        expected_model: Pydantic model class
        allow_repair: Whether to attempt repair on validation failure
        max_repair_attempts: Maximum creative repair attempts (mechanical repairs unlimited)
        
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
        log.warning(f"Initial validation failed: {exc}")
        
        if not allow_repair:
            raise
        
        # Attempt repair
        repaired_data = repair_gemini_response(
            raw_json,
            expected_model,
            exc,
            max_creative_repairs=max_repair_attempts
        )
        
        if repaired_data is None:
            log.error("Response repair failed")
            raise
        
        # Validate repaired response
        try:
            return expected_model.model_validate(repaired_data)
        except ValidationError as repair_exc:
            log.error(f"Repaired response still invalid: {repair_exc}")
            raise
