from rest_framework.exceptions import ValidationError


def optional_int_param(request, param_name):
    """Returns the integer parameter, None when absent, or a 400 error when it is not a number."""
    value = request.query_params.get(param_name)
    if not value:
        return None
    if not (value.isascii() and value.isdigit() and len(value) < 19):
        raise ValidationError({param_name: "Must be a number."})
    return int(value)


def safe_int_param(request, param_name, default_value, min_value=None, max_value=None):
    """Safely parse integer parameters from request with validation."""
    try:
        value = int(request.query_params.get(param_name, default_value))

        if min_value is not None:
            value = max(min_value, value)
        if max_value is not None:
            value = min(max_value, value)

        return value
    except (ValueError, TypeError):
        return default_value
