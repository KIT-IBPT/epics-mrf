"""
Generate `.db` and `.req` files for EVGs.
"""

import dataclasses
import enum
import typing

from .common import MRFCommon
from .constants import (
    DescriptionRecordType,
    Device,
    DeviceClass,
    FileType,
    FormFactor,
)


class EVG(MRFCommon):
    """
    Generates code for EVG devices.

    Args:
        file_type: Type of the file that is being generated.
        output_file: file object to which the output is written.
        device_config: device configuration for which the code shall be
            generated.
        address_offset: Offset that is added to all mememory addresses. This is
            useful if the register map of a device is mapped into the device’s
            memory at an offset (like the virtual EVRs inside an EVM).
        description_record_type: Record type that is used for description
            records. In general, `lso` records are the best choice, but they
            are only supported in recent releases of EPICS Base.
        pv_prefix: Prefix that is used for all record names.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        file_type: FileType,
        output_file: typing.TextIO,
        config: "EVGConfig",
        *,
        address_offset: int = 0,
        description_record_type: DescriptionRecordType = (
            DescriptionRecordType.LSO
        ),
        pv_prefix: str = "$(P)$(R)",
    ):
        super().__init__(
            file_type,
            output_file,
            address_offset=address_offset,
            description_record_type=description_record_type,
            pv_prefix=pv_prefix,
        )
        self._config = config

    def _common(self) -> None:
        self.write_template("evg-common")

        # The record type that is used for descriptions depends on a
        # compile-time option, so we cannot include the description records in
        # the “evg-common” template and generate them here instead.
        for index in range(0, 8):
            self.description(
                f"DBus:B{index}:Description",
                f"Description for dist. bus bit {index}",
            )
        for index in range(0, 8):
            self.description(
                f"Event:EvTrig{index}:Description",
                f"Description for event trigger {index}",
            )

        # We have to include the PV that triggers writing of all output records
        # in the “evg-common” template.
        self.add_to_write_all_pvs_list("Intrnl:WriteAll:Common")

    def _front_panel_input(self, input_number: int) -> None:
        input_description = f"FP input {input_number}"
        input_name = f"FPIn{input_number}"
        self._input(input_name, input_description, 0x0500 + 4 * input_number)
        # Gen. 2 devices also have a phase monitoring register for their
        # front-panel inputs.
        if self._config.feature_level == FeatureLevel.GEN2:
            self.write_template(
                "evg-template-fp-input-phase-monitoring",
                variables={
                    "INPUT_ADDR": self.render_address(
                        0x520 + 4 * input_number
                    ),
                    "INPUT_DESCRIPTION": input_description,
                    "INPUT_NAME": input_name,
                },
            )
            self.add_to_write_all_pvs_list(f"{input_name}:SamplingPhase")

    def _front_panel_output(self, output_number: int) -> None:
        address = 0x0400 + 2 * output_number
        self._output(
            f"FPOut{output_number}",
            f"front-panel output {output_number}",
            address,
        )

    def _input(  # pylint: disable=too-many-arguments
        self,
        input_name: str,
        input_description: str,
        input_address: int,
        *,
        input_installed_macro: str = "",
        input_installed_description: str = "",
    ) -> None:
        # TODO For gen2 devices, also add a record for the respective input
        #   state register. For performance reasons, we might only want to read
        #   the whole register once, and then extract the information for
        #   individual inputs into the respective records.
        # TODO For gen2 devices, the input mapping registers have additional
        #   fields for mapping to a sequence event mask bit, a sequence event
        #   enable bit, and for mapping to sequence external enable 0 and 1.
        self.write_template(
            "evg-template-input",
            variables={
                "INPUT_ADDR": self.render_address(input_address),
                "INPUT_DESCRIPTION": input_description,
                "INPUT_NAME": input_name,
            },
        )
        if input_installed_macro:
            self.write_template(
                "evg-template-input-installed",
                variables={
                    "INPUT_INSTALLED_DESCRIPTION": input_installed_description,
                    "INPUT_INSTALLED_MACRO": input_installed_macro,
                    "INPUT_NAME": input_name,
                },
            )
        self.description(
            f"{input_name}:Description", f"Description for {input_description}"
        )
        self.add_to_write_all_pvs_list(f"Intrnl:WriteAll:{input_name}")

    def _interrupts_mmap(self) -> None:
        raise NotImplementedError(
            "EVG devices that use memory-mapped I/O are not (yet) supported."
        )

    def _interrupts_udp_ip(self) -> None:
        self.write_template("evg-interrupts-udp-ip")
        self.add_to_write_all_pvs_list("Intrnl:WriteAll:IRQ")

    def _multiplexed_counter(self, mxc_number: int) -> None:
        mxc_addr = 0x0180 + 8 * mxc_number
        mxc_prescaler_addr = 0x0184 + 8 * mxc_number
        self.write_template(
            "evg-template-mxc",
            variables={
                "MXC_ADDR": self.render_address(mxc_addr),
                "MXC_NUM": str(mxc_number),
                "MXC_PRESCALER_ADDR": self.render_address(mxc_prescaler_addr),
            },
        )
        self.description(
            f"MXC{mxc_number}:Description", f"Description for MXC {mxc_number}"
        )
        self.add_to_write_all_pvs_list(f"Intrnl:WriteAll:MXC{mxc_number}")

    def _output(  # pylint: disable=too-many-arguments
        self,
        output_name: str,
        output_description: str,
        output_address: int,
        *,
        output_installed_macro: str = "",
        output_installed_description: str = "",
    ) -> None:
        # TODO For gen2 devices, there are lot of additional options that can
        #   be selected for the output mapping, so we need a different record
        #   template file. See Table 6 in section 2.12. (page 21) for details.
        self.write_template(
            "evg-template-output",
            variables={
                "OUTPUT_ADDR": self.render_address(output_address),
                "OUTPUT_DESCRIPTION": output_description,
                "OUTPUT_NAME": output_name,
            },
        )
        if output_installed_macro:
            self.write_template(
                "evg-template-output-installed",
                variables={
                    "OUTPUT_INSTALLED_DESCRIPTION": output_installed_description,
                    "OUTPUT_INSTALLED_MACRO": output_installed_macro,
                    "OUTPUT_NAME": output_name,
                },
            )
        self.description(
            f"{output_name}:Description",
            f"Description for {output_description}",
        )
        self.add_to_write_all_pvs_list(f"{output_name}:Map")

    def _universal_input(self, input_number: int) -> None:
        address = 0x0540 + 4 * input_number
        univ_in_module_first_input_num = input_number - input_number % 2
        univ_in_module_second_input_num = univ_in_module_first_input_num + 1
        self._input(
            f"UnivIn{input_number}",
            f"univ. input {input_number}",
            address,
            input_installed_macro=(
                f"UNIV_IN_{univ_in_module_first_input_num}_"
                f"{univ_in_module_second_input_num}_INSTALLED="
                "$(UNIV_IN_INSTALLED=0)"
            ),
            input_installed_description=(
                f"Universal input module {univ_in_module_first_input_num}/"
                f"{univ_in_module_second_input_num}"
            ),
        )

    def _universal_output(self, output_number: int) -> None:
        address = 0x0440 + 2 * output_number
        univ_out_module_first_output_num = output_number - output_number % 2
        univ_out_module_second_output_num = (
            univ_out_module_first_output_num + 1
        )
        self._output(
            f"UnivOut{output_number}",
            f"universal output {output_number}",
            address,
            output_installed_macro=(
                f"UNIV_OUT_{univ_out_module_first_output_num}_"
                f"{univ_out_module_second_output_num}_INSTALLED="
                "$(UNIV_OUT_INSTALLED=0)"
            ),
            output_installed_description=(
                f"Universal output module {univ_out_module_first_output_num}/"
                f"{univ_out_module_second_output_num}"
            ),
        )

    def _transition_board_input(self, input_number: int) -> None:
        address = 0x0600 + 4 * input_number
        tb_module_first_input_num = input_number - input_number % 2
        tb_module_second_input_num = tb_module_first_input_num + 1
        self._input(
            f"TBIn{input_number}",
            f"TB u. input {input_number}",
            address,
            input_installed_macro=(
                f"TB_UNIV_IN_{tb_module_first_input_num}_"
                f"{tb_module_second_input_num}_INSTALLED="
                "$(TB_UNIV_IN_INSTALLED=0)"
            ),
            input_installed_description=(
                f"TB univ. input module {tb_module_first_input_num}/"
                f"{tb_module_second_input_num}"
            ),
        )

    def generate(self) -> None:
        """
        Generate all code needed for the specified device.
        """
        # Check that a supported device has been passed.
        if self._config.device.device_class not in (
            DeviceClass.EVG,
            DeviceClass.EVM,
        ):
            raise ValueError(
                f"Cannot generate EVG code for {self._config.device}."
            )

        # Ensure that we start with a clean slate.
        self.clear_write_all_pvs_list()

        # Generate records, starting with the ones that are common to all
        # devices.
        self._common()

        # Interrupt handling. Which one we need depends on whether the device
        # is controlled through memory-mapped I/O or through the UDP/IP.
        if self._config.use_mmap:
            self._interrupts_mmap()
        else:
            self._interrupts_udp_ip()

        # Multiplexed counters.
        for index in range(0, 8):
            self._multiplexed_counter(index)

        # Front-panel outputs.
        for index in range(0, self._config.front_panel_outputs):
            self._front_panel_output(index)

        # Universal outputs.
        for index in range(0, self._config.universal_outputs):
            self._universal_output(index)

        # Front-panel inputs.
        for index in range(0, self._config.front_panel_inputs):
            self._front_panel_input(index)

        # Universal inputs.
        for index in range(0, self._config.universal_inputs):
            self._universal_input(index)

        # Transition-board inputs.
        for index in range(0, self._config.transition_board_inputs):
            self._transition_board_input(index)

        # Generate code specific to the VME-EVG-230.
        if (
            self._config.device.form_factor == FormFactor.VME
            and self._config.device.series == "230"
        ):
            self.write_template("evg-vme-230")

        # Generate code that is common to all devices using a modern firmware.
        if self._config.feature_level == FeatureLevel.GEN2:
            self.write_template("evg-common-gen2")
            # TODO Add to write-all list.

        # SFP module (there only is a single one, so we do not include a
        # number).
        self.sfp_module("SFP", 0x1200)

        # Generate record that links to all output records.
        self.fanout_for_write_all_pvs("Intrnl:WriteAll")


@dataclasses.dataclass
class EVGConfig:
    """
    Configuration for an EVG device.

    Contains information about the registers provided for the specific device
    type.
    """

    # Device to which this configuration applies.
    device: Device

    # Feature level supported by the device.
    feature_level: "FeatureLevel"

    # Tells whether the memory-mapped interface to the device is used.
    #
    # This is important because interrupt handling is implemented differently
    # for such devices when compared to devices that are controlled through
    # UDP/IP.
    use_mmap: bool

    # Number of front-panel inputs.
    front_panel_inputs: int = 0

    # Number of front-panel outputs.
    front_panel_outputs: int = 0

    # Number of transition-board inputs.
    transition_board_inputs: int = 0

    # Number of universal inputs.
    universal_inputs: int = 0

    # Number of universal outputs.
    universal_outputs: int = 0


class FeatureLevel(enum.Enum):
    """
    Feature level supported by a device.

    This can depend both on the hardware revision and firmware version
    installed on the hardware.
    """

    # Feature level that represents legacy firmware versions (00##) like they
    # are used for the old *-EVR-230 devices and the cPCI-EVR-300,
    # cPCI-EVRTG-300, and cRIO-EVR-300.
    GEN1 = 1

    # Feature level that represents modern firmware versions (02##) like they
    # are used for most -300 series devices (e.g. mTCA-EVR-300, PCIe-EVR-300DC,
    # and VME-EVR-300).
    #
    # Strictly speaking only firmware versions 0206 and newer are supported,
    # due to some address layout changes.
    GEN2 = 2


# Configuration for specific EVG devices.
_EVG_CONFIGS = {
    Device.VME_EVG_230: EVGConfig(
        device=Device.VME_EVG_230,
        feature_level=FeatureLevel.GEN1,
        use_mmap=False,
        front_panel_inputs=2,
        front_panel_outputs=4,
        transition_board_inputs=16,
        universal_inputs=4,
        universal_outputs=4,
    )
}


def generate_file(
    output_file: typing.TextIO,
    device: Device,
    file_type: FileType,
    desciption_record_type: DescriptionRecordType,
) -> None:
    """
    Generate a ``.db`` or ``.req`` file for the specified device.

    Args:
        output_file: file object to which the output is written.
        device: device for which the file shall be generated.
        file_type: type of the file that shall be generated.
        description_record_type: Record type that is used for description
            records. In general, `lso` records are the best choice, but they
            are only supported in recent releases of EPICS Base.
    """
    try:
        config = _EVG_CONFIGS[device]
    except KeyError:
        raise ValueError(  # pylint: disable=raise-missing-from
            f"Unsupported device: {device}"
        )
    EVG(
        file_type,
        output_file,
        config,
        description_record_type=desciption_record_type,
    ).generate()
