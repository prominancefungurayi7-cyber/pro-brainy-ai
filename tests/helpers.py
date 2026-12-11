def csrf_token(client):
    with client.session_transaction() as session:
        token = session.get('_csrf_token')
    if token is None:
        client.get('/dashboard')
        with client.session_transaction() as session:
            token = session.get('_csrf_token')
    if token is None:
        client.get('/login')
        with client.session_transaction() as session:
            token = session['_csrf_token']
    return token


def register_client(client, username='testuser', email='test@example.com'):
    client.get('/register')
    response = client.post('/register', data={
        '_csrf_token': csrf_token(client),
        'username': username,
        'email': email,
        'password': 'securepass123',
        'accept_terms': 'on',
    })
    assert response.status_code == 302, response.status_code
    return response


def run_docx_job(client, path, fields, filename, content):
    """Submit a Word file the way the browser does and fetch the result.

    Returns (submit_response, job_status, file_bytes or None). Tests run jobs
    inline (DOCUMENT_JOBS_INLINE), so the job has finished by the time the
    submit request returns.
    """
    from io import BytesIO

    response = client.post(path, data={
        '_csrf_token': csrf_token(client), **fields, 'file': (BytesIO(content), filename),
    }, content_type='multipart/form-data', headers={'Accept': 'application/json'})
    if response.status_code != 202:
        return response, response.get_json(silent=True), None
    job = client.get(response.get_json()['status_url']).get_json()
    data = client.get(job['download_url']).data if job.get('download_url') else None
    return response, job, data
