from config import settings
from github import Github, Auth


class GithubApp:
    """Singleton for GitHub App authentication and API requests"""
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def get_auth_for_installation(self, installation_id: int) -> Auth.AppInstallationAuth:
        """Get authenticated GitHub Auth object for an installation"""

        app_id = int(settings.github_app_id)
        private_key = settings.github_private_key

        if isinstance(private_key, str):
            private_key = private_key.replace('\\n', '\n').strip()

        return Auth.AppAuth(app_id, private_key).get_installation_auth(installation_id)

    async def get_github_client(self, installation_id: int) -> Github:
        """Get authenticated GitHub client for an installation"""
        try:
            auth = self.get_auth_for_installation(installation_id)
            return Github(auth=auth)
        except Exception as e:
            raise RuntimeError(f"Failed to authenticate with GitHub: {str(e)}")

    async def get_headers_for_installation(self, installation_id: int) -> dict:
        """Get HTTP headers for authenticated requests to GitHub API"""
        auth = self.get_auth_for_installation(installation_id)
        # Note: PyGithub handles token retrieval and caching internally
        token = auth.token
        return {
            'Accept': 'application/vnd.github.v3+json',
            'Authorization': f'token {token}',
            'User-Agent': 'FluentDocs-Agent',
        }


def get_github_app() -> GithubApp:
    """Get the singleton GitHub App instance"""
    return GithubApp()
