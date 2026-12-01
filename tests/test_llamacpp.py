"""Loopback protocol tests; model inference has separate real evidence."""
import json,unittest
from unittest.mock import patch
from mist.llamacpp import LlamaCppProvider
from mist.errors import MistError
from mist.schemas import Envelope,ModelConfig,GenerationRequest,ConversationMessage,Role

class Response:
 def __init__(self,value,status=200):self.value=value;self.status=status
 def read(self,*args):return json.dumps(self.value).encode()
class Connection:
 def __init__(self,*a,**kw):self.sock=None;self.responses=[];self.requests=[]
 def request(self,*a,**kw):self.requests.append(a)
 def getresponse(self):return self.responses.pop(0)
 def close(self):pass

class LocalProviderTests(unittest.TestCase):
 def setUp(self):
  self.key_patch=patch('mist.llamacpp.runtime_key',return_value='a'*64);self.key_patch.start()
 def tearDown(self):self.key_patch.stop()
 def envelope(self,**changes):
  data={'id':'local','provider':'llamacpp','model_id':'lfm-local','external':False,'destination':'llamacpp-local'};data.update(changes)
  return Envelope(model=ModelConfig(**data),request=GenerationRequest(messages=(ConversationMessage(role=Role.SYSTEM,content='Responda em português.'),ConversationMessage(role=Role.USER,content='2+2?'))))
 def test_local_model_identity_and_bounded_generation(self):
  connection=Connection();connection.responses=[Response({'data':[{'id':'lfm-local'}]}),Response({'default_generation_settings':{'n_ctx':4096}}),Response({'prompt':'synthetic templated input'}),Response({'tokens':[1,2,3]}),Response({'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'Quatro.'}}]})]
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection) as constructor:
   self.assertEqual(LlamaCppProvider(max_tokens=32).generate(self.envelope()),'Quatro.')
   self.assertEqual(constructor.call_args.args,('127.0.0.1',18080))
  self.assertEqual(json.loads(connection.requests[-1][2])['max_tokens'],32)
 def test_wrong_running_model_is_rejected_before_chat(self):
  connection=Connection();connection.responses=[Response({'data':[{'id':'other'}]})]
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection):
   with self.assertRaises(MistError):LlamaCppProvider().generate(self.envelope())
  self.assertEqual(len(connection.requests),1)
 def test_local_stream_publishes_partial_text_and_requires_stop(self):
  from mist.execution import Execution
  class Stream:
   status=200
   def __init__(self):
    self.parts=[b'data: {"choices":[{"delta":{"content":"Ol"},"finish_reason":null}]}\n\n',
     'data: {"choices":[{"delta":{"content":"á Mist"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'.encode(),b'']
   def getheader(self,*args):return 'text/event-stream'
   def read1(self,*args):return self.parts.pop(0)
  connection=Connection();connection.responses=[Response({'data':[{'id':'lfm-local'}]}),Response({'default_generation_settings':{'n_ctx':4096}}),Response({'prompt':'input'}),Response({'tokens':[1,2]}),Stream()]
  events=[]
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection):
   result=LlamaCppProvider(max_tokens=32).generate_stream(self.envelope(),Execution(events.append))
  self.assertEqual(result,'Olá Mist')
  self.assertEqual([e.text for e in events if e.kind=='replace'],['Ol','Olá Mist'])
  self.assertTrue(json.loads(connection.requests[-1][2])['stream'])
 def test_remote_destinations_are_never_used(self):
  with patch('mist.llamacpp.http.client.HTTPConnection') as constructor:
   with self.assertRaises(MistError):LlamaCppProvider().generate(self.envelope(external=True))
   constructor.assert_not_called()
 def test_truncated_and_tool_responses_do_not_become_completed_text(self):
  for choice in ({'finish_reason':'length','message':{'role':'assistant','content':'partial'}}, {'finish_reason':'stop','message':{'role':'assistant','content':'text','tool_calls':[{}]}}):
   connection=Connection();connection.responses=[Response({'data':[{'id':'lfm-local'}]}),Response({'default_generation_settings':{'n_ctx':4096}}),Response({'prompt':'synthetic templated input'}),Response({'tokens':[1,2,3]}),Response({'choices':[choice]})]
   with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection):
    with self.assertRaises(MistError):LlamaCppProvider().generate(self.envelope())

 def test_running_context_limit_blocks_before_inference(self):
  connection=Connection();connection.responses=[Response({'data':[{'id':'lfm-local'}]}),Response({'default_generation_settings':{'n_ctx':512}}),Response({'prompt':'input'}),Response({'tokens':[1]*300})]
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection):
   with self.assertRaises(MistError):LlamaCppProvider(max_tokens=256).generate(self.envelope())
  self.assertEqual([r[1] for r in connection.requests],['/v1/models','/props','/apply-template','/tokenize'])

 def test_cancelled_socket_failure_remains_cancellation(self):
  from mist.execution import Execution
  from mist.errors import ErrorCode
  execution=Execution()
  class Interrupted(Connection):
   def request(inner,*args,**kwargs):
    execution.cancel()
    raise OSError('socket interrupted')
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=Interrupted()):
   with self.assertRaises(MistError) as caught:LlamaCppProvider().generate_stream(self.envelope(),execution)
  self.assertEqual(caught.exception.code,ErrorCode.CANCELLED)

 def test_host_selected_port_stays_loopback_and_validates_identity(self):
  connection=Connection();connection.responses=[Response({'data':[{'id':'other'}]})]
  with patch('mist.llamacpp.http.client.HTTPConnection',return_value=connection) as constructor:
   with self.assertRaises(MistError):LlamaCppProvider(port=18081).generate(self.envelope())
   self.assertEqual(constructor.call_args.args,('127.0.0.1',18081))
  self.assertEqual(len(connection.requests),1)
 def test_invalid_ports_are_rejected(self):
  for port in (True,0,80,65536,'18081'):
   with self.assertRaises(ValueError):LlamaCppProvider(port=port)
