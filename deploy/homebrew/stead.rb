class Stead < Formula
  include Language::Python::Virtualenv

  desc "Local-first context system and autonomous factories over plain Markdown + Git"
  homepage "https://github.com/TheShinySylveon/stead"
  url "https://github.com/TheShinySylveon/stead/archive/refs/tags/v0.6.5.tar.gz"
  sha256 "e5f9e9bcf23d8a2fd7de2a833c1f419e4cfd5af1c9a3e7247e73fc5be89e5671"
  license "Apache-2.0"
  head "https://github.com/TheShinySylveon/stead.git", branch: "main"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "0.6.5", shell_output("#{bin}/stead version")
    system bin/"stead", "--root", testpath/"ws", "init"
    system bin/"stead", "--root", testpath/"ws", "doctor"
  end
end
