"""Final automatic mission settings, isolated from inherited experiment overrides."""

ENVIRONMENT = {"STARSHIP16_PROFILE": "full"}
CLEAR_PREFIX = "STARSHIP16_"
START_ATTEMPTS = 3  # start again when the controller reports a start that cannot fly
SPAWN_Y = 0.348  # as saved by close_machine_lifespan: the feet of the tower just touch the ground
