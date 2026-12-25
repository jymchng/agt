"""Adds "Signed-off-by" to the commits agt makes in agent worktrees (as `git commit -s`).

Shows: wrapping a component, that is, subclassing one of agt's own parts. The
daemon builds this one when it starts, so restart it after installing.
"""

version = "1.0"


def activate(api):
    def signing(Git):
        class SigningGit(Git):
            async def commit_all(self, path, message, author=None):
                name = (await self.check("config", "user.name", cwd=path)).strip()
                email = (await self.check("config", "user.email", cwd=path)).strip()
                trailer = f"Signed-off-by: {name} <{email}>"
                if trailer not in message:
                    message = f"{message.rstrip()}\n\n{trailer}"
                return await super().commit_all(path, message, author)

        return SigningGit

    api.wrap_component("workspace.git", signing)
