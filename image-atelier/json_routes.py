"""App endpoints already return JSON primitives, or an explicit HTTP response.

Return JSONResponse before FastAPI's generic encoder walks every scalar and
performs dataclass/model introspection. Native crashes on this installation
repeatedly occurred in that walk during API response serialization.
This is an app-scoped workaround, not a patch to FastAPI or CPython.
"""
import inspect
from functools import wraps
from fastapi.responses import JSONResponse,Response
from fastapi.routing import APIRoute
from fastapi.datastructures import DefaultPlaceholder


class PrimitiveJSONRoute(APIRoute):
    def __init__(self,path,endpoint,**kwargs):
        # Explicit response models keep FastAPI's validation/serialization.
        model=kwargs.get('response_model')
        if isinstance(model,DefaultPlaceholder):model=model.value
        if path.startswith('/api/') and model is None:
            original=endpoint
            status=kwargs.get('status_code') or 200
            def response(value):
                return value if isinstance(value,Response) else JSONResponse(value,status_code=status)
            if inspect.iscoroutinefunction(original):
                @wraps(original)
                async def endpoint(*args,**values):return response(await original(*args,**values))
            else:
                @wraps(original)
                def endpoint(*args,**values):return response(original(*args,**values))
        super().__init__(path,endpoint,**kwargs)
