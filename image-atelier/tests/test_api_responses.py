import json,tempfile,threading,unittest,uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI,HTTPException
from fastapi.responses import Response
from fastapi.testclient import TestClient
from PIL import Image
from server import create_app
from json_routes import PrimitiveJSONRoute
from imaging import png


class JSONRoutes(unittest.TestCase):
    def test_sync_async_status_and_explicit_responses_skip_generic_encoder(self):
        app=FastAPI();app.router.route_class=PrimitiveJSONRoute
        value={'text':'日本語','nested':[True,False,None,3,1.5,{'coords':[[2,4]]}]}
        @app.get('/api/sync',status_code=201)
        def sync():return value
        @app.get('/api/async')
        async def async_endpoint():return value
        @app.get('/api/file')
        def file():return Response(b'\x89PNG\r\n',media_type='image/png',headers={'X-Test':'preserved'})
        with TestClient(app) as client,patch('fastapi.routing.jsonable_encoder',side_effect=AssertionError('Generic encoder must not run')):
            self.assertEqual(client.get('/api/sync').status_code,201)
            self.assertEqual(client.get('/api/async').json(),value)
            image=client.get('/api/file');self.assertEqual(image.content,b'\x89PNG\r\n');self.assertEqual(image.headers['x-test'],'preserved')

    def test_real_polling_jobs_submission_and_image_downloads_skip_generic_encoder(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(Path(folder),run_worker=False,mock_gate=threading.Event())
            store=app.state.store
            asset=store.asset(png(Image.new('RGB',(1024,1024),'white')))
            with closing(store.db),TestClient(app) as client,patch('gpu_status.inventory',return_value=[]),patch('fastapi.routing.jsonable_encoder',side_effect=AssertionError('Generic encoder must not run')):
                boot=client.get('/api/bootstrap');self.assertEqual(boot.status_code,200)
                headers={'X-Atelier-Token':boot.json()['token']}
                for path in ('worker/health','jobs','usage-summary','local-edits','presets','upscale/jobs','vram/status'):
                    result=client.get('/api/'+path);self.assertEqual(result.status_code,200,path);result.json()
                body={'id':str(uuid.uuid4()),'mode':'generate','provider':'mock','model':'gpt-image-2.5-sunburst','quality':'medium','width':1024,'height':1024,'prompt':'a blue cube','refs':[],'strokes':[]}
                self.assertEqual(client.post('/api/jobs',json=body).status_code,403)
                submitted=client.post('/api/jobs',json=body,headers=headers);self.assertEqual(submitted.status_code,200)
                self.assertEqual(client.get('/api/jobs/'+body['id']).json()['id'],body['id'])
                self.assertEqual(client.get('/api/jobs').json()[0]['params']['prompt'],'a blue cube')
                self.assertEqual(client.get('/api/assets/'+asset['id']+'/image').headers['content-type'],'image/png')
                self.assertEqual(client.post('/api/prompt',json=body,headers=headers).status_code,200)
                self.assertEqual(client.get('/api/jobs/not-a-valid-id').status_code,400)

    def test_declared_response_models_still_validate(self):
        app=FastAPI();app.router.route_class=PrimitiveJSONRoute
        @app.get('/api/model',response_model=dict[str,int])
        def model():return {'value':'4'}
        with TestClient(app) as client:self.assertEqual(client.get('/api/model').json(),{'value':4})
