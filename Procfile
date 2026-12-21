web: gunicorn --env SOCKETIO_ASYNC_MODE=gevent --env DEMO_MODE=false -k geventwebsocket.gunicorn.workers.GeventWebSocketWorker -w 1 -b 0.0.0.0:$PORT run:app
