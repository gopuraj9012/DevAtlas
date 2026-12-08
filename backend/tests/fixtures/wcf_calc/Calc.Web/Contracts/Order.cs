using System.Runtime.Serialization;

namespace Calc.Web
{
    [DataContract(Namespace = "http://contoso.com/calc/data")]
    public class Order
    {
        [DataMember]
        public int Id { get; set; }

        [DataMember]
        public string Customer { get; set; }

        [DataMember]
        public decimal Total { get; set; }
    }
}
