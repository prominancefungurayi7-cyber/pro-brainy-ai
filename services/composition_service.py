from services.long_form import write_long_form

COMPOSITION_STRUCTURE = (
    'Give it a clear beginning that draws the reader in, a middle that develops the story, '
    'description or argument in order, and an ending that resolves it. If the topic asks for '
    'a story, tell it with vivid but simple description, believable characters and some '
    'dialogue where it fits. '
)


def generate_composition(topic, word_count=300, education_level='Primary school'):
    return write_long_form('composition', COMPOSITION_STRUCTURE, topic, word_count,
                           education_level)
