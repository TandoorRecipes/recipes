class CacheHelper:
    space = None

    PROPERTY_TYPE_CACHE_KEY = None

    def __init__(self, space):
        self.space = space

        self.PROPERTY_TYPE_CACHE_KEY = f'SPACE_{space.id}_PROPERTY_TYPES'
