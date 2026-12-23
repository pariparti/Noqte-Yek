from aiogram.fsm.state import State, StatesGroup


class RegistrationStates(StatesGroup):
    full_name = State()
    phone = State()
    national_id = State()
    address = State()
    postal_code = State()
    confirm = State()


class CardPaymentStates(StatesGroup):
    waiting_tx_hash = State()
