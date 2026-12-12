from services.long_form import write_long_form

ESSAY_STRUCTURE = (
    'Open with an introduction that sets out the focus or position. Give each body '
    'paragraph one main point, opened by a clear topic sentence and supported with '
    'explanation and examples. End with a conclusion that draws the argument together '
    'and answers the topic, without simply repeating earlier sentences. '
)


def generate_essay(topic, word_count=500, education_level='Primary school'):
    return write_long_form('essay', ESSAY_STRUCTURE, topic, word_count, education_level)
