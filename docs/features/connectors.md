<!-- prettier-ignore -->
!!! warning
    Connectors are currently in a beta stage.

## Connectors

Connectors are a powerful add-on component to TandoorRecipes.
They allow for certain actions to be translated to api calls to external services.

<!-- prettier-ignore -->
!!! danger
    In order for this application to push data to external providers it needs to store authentication information.
    Please use read only/separate accounts or app passwords wherever possible.

for the configuration please see [Configuration](https://docs.tandoor.dev/system/configuration/#connectors)

## Current Connectors

### HomeAssistant

Syncs your shopping list one-way to a HomeAssistant todo list:

- **Created:** adds the item, including entries added from a recipe.
- **Deleted:** removes the item, if it was not renamed in HomeAssistant.
- **Updated:** does nothing.

#### How to configure

1. In HomeAssistant, generate a Long-Lived Access Token on your profile page.
    ![Profile Page](https://github.com/TandoorRecipes/recipes/assets/7824786/15ebeec5-5be3-48db-97d1-c698405db533)
2. In HomeAssistant, get or create the todo list you want to sync to.
    ![Todos Viewer](https://github.com/TandoorRecipes/recipes/assets/7824786/506c4c34-3d40-48ae-a80c-e50374c5c618)
3. In Tandoor, create a HomeAssistant connector under **Database** → **Connectors**:
    - **Url:** including the `/api` suffix, e.g. `http://homeassistant.local:8123/api`.
    - **Access Token:** the token from step 1.
    - **Todo entity:** the full entity ID, e.g. `todo.shopping`.
    - **Events:** all disabled by default, enable the ones you want to sync.

<!-- prettier-ignore -->
!!! warning
    If your HomeAssistant URL resolves to a local network address, the server administrator must list its host in
    [`DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS`](../system/configuration.md#local-network-requests), e.g.
    `DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS=homeassistant.local:8123`.
