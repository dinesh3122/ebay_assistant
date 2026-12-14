from types import ModuleType

from ebay_negotiation_agent.matching.configuration import matching_service_from_env
from ebay_negotiation_agent.matching.resnet10_factory import TimmResNet10Encoder
from ebay_negotiation_agent.matching.service import ResNet10ImageProvider


def test_default_configuration_uses_a_lazy_resnet_encoder():
    service = matching_service_from_env(environ={})

    assert service.semantic_provider is None
    assert isinstance(service.image_provider, ResNet10ImageProvider)
    assert isinstance(service.image_provider.model, TimmResNet10Encoder)
    assert service.image_provider.model._model is None
    assert service.image_provider.model.model_id == "hf-hub:timm/resnet10t.c3_in1k@fef8ff3"


def test_environment_configures_cohere_and_custom_image_encoder():
    calls = []

    class SemanticProvider:
        def __init__(self, api_key, model):
            calls.append(("cohere", api_key, model))

        def score(self, query, listings):
            return {}

    class ImageEncoder:
        def __call__(self, image):
            return [1.0]

    encoder_module = ModuleType("fake_encoder_module")
    encoder_module.build = lambda: ImageEncoder()

    service = matching_service_from_env(
        environ={
            "COHERE_API_KEY": "test-key",
            "COHERE_EMBED_MODEL": "embed-test",
            "RESNET10_ENCODER_FACTORY": "fake_encoder_module:build",
        },
        cohere_provider_factory=SemanticProvider,
        module_importer=lambda name: encoder_module,
    )

    assert calls == [("cohere", "test-key", "embed-test")]
    assert service.semantic_provider.__class__ is SemanticProvider
    assert isinstance(service.image_provider, ResNet10ImageProvider)
    assert isinstance(service.image_provider.model, ImageEncoder)
